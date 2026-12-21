"""Trace/span read queries. Listing queries never load payload columns (they are `deferred`)."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Literal

from sqlalchemy import Select, String, and_, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.pagination import decode_cursor, encode_cursor
from app.models import Span, Trace

SortField = Literal["start_time", "duration_ms", "total_tokens", "estimated_cost"]


@dataclass
class TraceFilters:
    start: datetime | None = None
    end: datetime | None = None
    status: list[str] = field(default_factory=list)
    environment: list[str] = field(default_factory=list)
    model: list[str] = field(default_factory=list)
    provider: list[str] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    session_id: str | None = None
    min_latency_ms: int | None = None
    max_latency_ms: int | None = None
    min_cost: float | None = None
    max_cost: float | None = None
    min_tokens: int | None = None
    max_tokens: int | None = None
    search: str | None = None
    source: str | None = None
    prompt_version_id: uuid.UUID | None = None


def _sort_column(sort: SortField):  # type: ignore[no-untyped-def]
    return {
        "start_time": Trace.start_time,
        "duration_ms": func.coalesce(Trace.duration_ms, -1),
        "total_tokens": Trace.total_tokens,
        "estimated_cost": Trace.estimated_cost,
    }[sort]


def apply_filters(q: Select[Any], project_id: uuid.UUID, f: TraceFilters) -> Select[Any]:
    q = q.where(Trace.project_id == project_id)
    if f.start:
        q = q.where(Trace.start_time >= f.start)
    if f.end:
        q = q.where(Trace.start_time <= f.end)
    if f.status:
        q = q.where(Trace.status.in_(f.status))
    if f.environment:
        q = q.where(Trace.environment.in_(f.environment))
    if f.model:
        # match on primary model or on any span model
        span_match = select(Span.trace_id).where(Span.project_id == project_id, Span.model_identifier.in_(f.model))
        q = q.where(or_(Trace.primary_model.in_(f.model), Trace.id.in_(span_match)))
    if f.provider:
        q = q.where(Trace.primary_provider.in_(f.provider))
    if f.session_id:
        q = q.where(Trace.session_id == f.session_id)
    if f.min_latency_ms is not None:
        q = q.where(Trace.duration_ms >= f.min_latency_ms)
    if f.max_latency_ms is not None:
        q = q.where(Trace.duration_ms <= f.max_latency_ms)
    if f.min_cost is not None:
        q = q.where(Trace.estimated_cost >= f.min_cost)
    if f.max_cost is not None:
        q = q.where(Trace.estimated_cost <= f.max_cost)
    if f.min_tokens is not None:
        q = q.where(Trace.total_tokens >= f.min_tokens)
    if f.max_tokens is not None:
        q = q.where(Trace.total_tokens <= f.max_tokens)
    if f.source:
        q = q.where(Trace.source == f.source)
    if f.prompt_version_id:
        q = q.where(Trace.prompt_version_id == f.prompt_version_id)
    for tag in f.tags:
        # JSON array containment, portable: match the serialized element.
        q = q.where(cast(Trace.tags, String).like(f'%"{tag.replace("%", "")}"%'))
    if f.search:
        term = f.search.strip()
        like = f"%{term.lower()}%"
        span_names = select(Span.trace_id).where(Span.project_id == project_id, func.lower(Span.name).like(like))
        q = q.where(
            or_(
                Trace.trace_identifier == term,
                func.lower(Trace.name).like(like),
                Trace.session_id == term,
                Trace.request_id == term,
                Trace.user_identifier == term,
                Trace.id.in_(span_names),
            )
        )
    return q


class TraceRepository:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def list(
        self,
        project_id: uuid.UUID,
        filters: TraceFilters,
        *,
        sort: SortField = "start_time",
        direction: Literal["asc", "desc"] = "desc",
        limit: int = 50,
        cursor: str | None = None,
        with_total: bool = False,
    ) -> tuple[list[Trace], str | None, int | None]:
        col = _sort_column(sort)
        q = apply_filters(select(Trace), project_id, filters)
        if cursor:
            value, row_id = decode_cursor(cursor)
            rid = uuid.UUID(row_id)
            if direction == "desc":
                q = q.where(or_(col < value, and_(col == value, Trace.id < rid)))
            else:
                q = q.where(or_(col > value, and_(col == value, Trace.id > rid)))
        order = (col.desc(), Trace.id.desc()) if direction == "desc" else (col.asc(), Trace.id.asc())
        rows = list((await self.db.scalars(q.order_by(*order).limit(limit + 1))).all())
        next_cursor = None
        if len(rows) > limit:
            rows = rows[:limit]
            last = rows[-1]
            raw = {
                "start_time": last.start_time,
                "duration_ms": last.duration_ms if last.duration_ms is not None else -1,
                "total_tokens": last.total_tokens,
                "estimated_cost": float(last.estimated_cost or 0),
            }[sort]
            next_cursor = encode_cursor(raw, last.id)
        total = None
        if with_total:
            total = await self.db.scalar(apply_filters(select(func.count(Trace.id)), project_id, filters))
        return rows, next_cursor, total

    async def get(self, project_id: uuid.UUID, ref: str) -> Trace | None:
        from sqlalchemy.orm import undefer

        q = select(Trace).options(undefer(Trace.input), undefer(Trace.output)).where(Trace.project_id == project_id)
        try:
            tid = uuid.UUID(ref)
            q = q.where(or_(Trace.id == tid, Trace.trace_identifier == ref))
        except ValueError:
            q = q.where(Trace.trace_identifier == ref)
        return await self.db.scalar(q)

    async def spans(self, trace_id: uuid.UUID) -> list[Span]:
        return list((await self.db.scalars(select(Span).where(Span.trace_id == trace_id).order_by(Span.start_time, Span.level))).all())

    async def span(self, project_id: uuid.UUID, span_id: uuid.UUID) -> Span | None:
        from sqlalchemy.orm import undefer

        return await self.db.scalar(
            select(Span).options(undefer(Span.input), undefer(Span.output)).where(Span.id == span_id, Span.project_id == project_id)
        )

    async def facets(self, project_id: uuid.UUID) -> dict[str, list[str]]:
        envs = await self.db.scalars(select(Trace.environment).where(Trace.project_id == project_id).distinct())
        models = await self.db.scalars(
            select(Span.model_identifier).where(Span.project_id == project_id, Span.model_identifier.is_not(None)).distinct()
        )
        providers = await self.db.scalars(
            select(Span.provider).where(Span.project_id == project_id, Span.provider.is_not(None)).distinct()
        )
        types = await self.db.scalars(select(Span.type).where(Span.project_id == project_id).distinct())
        tag_rows = await self.db.scalars(
            select(Trace.tags).where(Trace.project_id == project_id).order_by(Trace.start_time.desc()).limit(2000)
        )
        tags: set[str] = set()
        for t in tag_rows:
            tags.update(t or [])
        return {
            "environments": sorted({e for e in envs if e}),
            "models": sorted({m for m in models if m}),
            "providers": sorted({p for p in providers if p}),
            "span_types": sorted({t for t in types if t}),
            "tags": sorted(tags)[:200],
        }


def self_times_ms(spans: list[Span]) -> dict[uuid.UUID, int]:
    """Self time = span duration minus the union of its children's intervals (clipped to the parent).

    Highlights where time is actually spent rather than inherited from nested work (FR-079).
    """
    by_parent: dict[uuid.UUID, list[Span]] = {}
    for s in spans:
        if s.parent_span_id is not None:
            by_parent.setdefault(s.parent_span_id, []).append(s)
    out: dict[uuid.UUID, int] = {}
    for s in spans:
        if s.duration_ms is None or s.end_time is None:
            continue
        intervals = sorted(
            (max(c.start_time, s.start_time), min(c.end_time, s.end_time))
            for c in by_parent.get(s.id, [])
            if c.end_time is not None and c.end_time > s.start_time and c.start_time < s.end_time
        )
        covered = 0.0
        cur_start = cur_end = None
        for a, b in intervals:
            if cur_end is None or a > cur_end:
                if cur_end is not None:
                    covered += (cur_end - cur_start).total_seconds()
                cur_start, cur_end = a, b
            else:
                cur_end = max(cur_end, b)
        if cur_end is not None:
            covered += (cur_end - cur_start).total_seconds()
        out[s.id] = max(0, s.duration_ms - int(covered * 1000))
    return out
