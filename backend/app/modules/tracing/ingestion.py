"""Trace ingestion: validation → redaction → cost estimation → idempotent upsert → rollups."""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.redaction import Redactor
from app.core.telemetry import INGESTED_SPANS
from app.models import Project, Span, Trace
from app.modules.providers.pricing import PricingResolver, estimate_cost
from app.modules.tracing.schemas import SpanIn, TraceIn

MAX_PAYLOAD_CHARS = 200_000  # per input/output field; larger payloads are truncated with a marker


def _duration_ms(start: datetime | None, end: datetime | None) -> int | None:
    if start is None or end is None:
        return None
    return max(0, int((end - start).total_seconds() * 1000))


def _truncate(value: Any) -> Any:
    if isinstance(value, str) and len(value) > MAX_PAYLOAD_CHARS:
        return value[:MAX_PAYLOAD_CHARS] + f"… [truncated {len(value) - MAX_PAYLOAD_CHARS} chars]"
    return value


@dataclass
class IngestStats:
    traces: int = 0
    spans: int = 0
    redactions: int = 0


class TraceIngestionService:
    def __init__(self, db: AsyncSession, project: Project, source: str = "rest", is_demo: bool = False) -> None:
        self.db = db
        self.project = project
        self.source = source
        self.is_demo = is_demo
        settings = project.settings or {}
        self.redactor = Redactor.from_policy(settings.get("redaction"))
        self.store_payloads = settings.get("store_payloads", True)
        self._pricing: PricingResolver | None = None

    def _payload(self, value: Any) -> Any:
        if not self.store_payloads:
            return None
        if self.redactor is not None:
            value = self.redactor.apply(value)
        return _truncate(value)

    async def ingest(self, traces: list[TraceIn], *, commit: bool = True) -> tuple[list[Trace], IngestStats]:
        stats = IngestStats()
        if self._pricing is None:
            self._pricing = await PricingResolver.load(self.db, self.project.id)

        identifiers = [t.trace_id for t in traces]
        existing = {
            t.trace_identifier: t
            for t in (
                await self.db.scalars(
                    select(Trace).where(Trace.project_id == self.project.id, Trace.trace_identifier.in_(identifiers))
                )
            ).all()
        }
        persisted: list[Trace] = []
        for tin in traces:
            trace = existing.get(tin.trace_id)
            trace = await self._upsert_trace(trace, tin)
            persisted.append(trace)
            stats.traces += 1
            stats.spans += len(tin.spans)

        await self.db.flush()
        span_rows = await self._upsert_spans(persisted, traces)
        await self.db.flush()
        self._link_parents(span_rows)
        self._rollup(persisted, traces, span_rows)
        if self.redactor is not None:
            stats.redactions = self.redactor.count
        INGESTED_SPANS.labels(self.source).inc(stats.spans)
        if commit:
            await self.db.commit()
        return persisted, stats

    async def _upsert_trace(self, trace: Trace | None, tin: TraceIn) -> Trace:
        start = tin.start_time or min(s.start_time for s in tin.spans)
        if trace is None:
            trace = Trace(
                id=uuid.uuid4(),
                project_id=self.project.id,
                trace_identifier=tin.trace_id,
                start_time=start,
                source=self.source,
                is_demo=self.is_demo,
                tags=[],
                metadata_={},
            )
            self.db.add(trace)
        else:
            trace.start_time = min(trace.start_time, start)
        trace.name = tin.name if tin.name != "trace" or not trace.name else trace.name
        trace.session_id = tin.session_id or trace.session_id
        trace.user_identifier = tin.user_id or trace.user_identifier
        trace.request_id = tin.request_id or trace.request_id
        trace.environment = tin.environment
        if tin.input is not None:
            trace.input = self._payload(tin.input)
        if tin.output is not None:
            trace.output = self._payload(tin.output)
        if tin.end_time:
            trace.end_time = max(trace.end_time, tin.end_time) if trace.end_time else tin.end_time
        trace.tags = sorted(set(trace.tags or []) | set(tin.tags))
        trace.metadata_ = {**(trace.metadata_ or {}), **(self.redactor.apply(tin.metadata) if self.redactor else tin.metadata)}
        if tin.prompt_version_id:
            trace.prompt_version_id = tin.prompt_version_id
        if tin.status:
            trace.status = tin.status
        return trace

    async def _upsert_spans(self, persisted: list[Trace], traces: list[TraceIn]) -> dict[uuid.UUID, list[Span]]:
        keys = [(tr.id, s.span_id) for tr, tin in zip(persisted, traces, strict=True) for s in tin.spans]
        existing: dict[tuple[uuid.UUID, str], Span] = {}
        if keys:
            for chunk_start in range(0, len(keys), 500):
                chunk = keys[chunk_start : chunk_start + 500]
                trace_ids = list({k[0] for k in chunk})
                rows = (
                    await self.db.scalars(
                        select(Span).where(
                            Span.trace_id.in_(trace_ids),
                            tuple_(Span.trace_id, Span.span_identifier).in_(chunk),
                        )
                    )
                ).all()
                existing.update({(r.trace_id, r.span_identifier): r for r in rows})

        by_trace: dict[uuid.UUID, list[Span]] = defaultdict(list)
        for trace, tin in zip(persisted, traces, strict=True):
            for sin in tin.spans:
                span = existing.get((trace.id, sin.span_id))
                if span is None:
                    span = Span(id=uuid.uuid4(), trace_id=trace.id, project_id=self.project.id, span_identifier=sin.span_id)
                    self.db.add(span)
                self._apply_span(span, sin)
                by_trace[trace.id].append(span)
        # Include previously stored spans of these traces so parent links and rollups are complete.
        stored = (
            await self.db.scalars(select(Span).where(Span.trace_id.in_([t.id for t in persisted])))
        ).all()
        for s in stored:
            if s not in by_trace[s.trace_id]:
                by_trace[s.trace_id].append(s)
        return by_trace

    def _apply_span(self, span: Span, sin: SpanIn) -> None:
        span.parent_span_identifier = sin.parent_span_id
        span.name = sin.name
        span.type = sin.type
        span.provider = sin.provider
        span.model_identifier = sin.model
        span.input = self._payload(sin.input)
        span.output = self._payload(sin.output)
        span.start_time = sin.start_time
        span.end_time = sin.end_time
        span.duration_ms = _duration_ms(sin.start_time, sin.end_time)
        span.time_to_first_token_ms = sin.time_to_first_token_ms
        span.input_tokens = sin.input_tokens
        span.output_tokens = sin.output_tokens
        span.total_tokens = (
            (sin.input_tokens or 0) + (sin.output_tokens or 0) if sin.input_tokens is not None or sin.output_tokens is not None else None
        )
        assert self._pricing is not None
        quote = self._pricing.quote(sin.model, sin.start_time, sin.provider)
        span.estimated_cost = estimate_cost(sin.input_tokens, sin.output_tokens, quote)
        span.pricing_id = quote.pricing_id if quote else None
        span.status = sin.status
        span.error = sin.error.model_dump() if sin.error else None
        if span.error and self.redactor is not None:
            span.error = self.redactor.apply(span.error)
        span.metadata_ = self.redactor.apply(sin.metadata) if self.redactor else sin.metadata

    def _link_parents(self, by_trace: dict[uuid.UUID, list[Span]]) -> None:
        for spans in by_trace.values():
            index = {s.span_identifier: s for s in spans}
            for s in spans:
                parent = index.get(s.parent_span_identifier) if s.parent_span_identifier else None
                s.parent_span_id = parent.id if parent is not None and parent is not s else None
            for s in spans:
                depth, cur, seen = 0, s, set()
                while cur.parent_span_identifier and cur.parent_span_identifier in index and cur.span_identifier not in seen:
                    seen.add(cur.span_identifier)
                    cur = index[cur.parent_span_identifier]
                    depth += 1
                    if depth > 64:
                        break
                s.level = depth

    def _rollup(self, persisted: list[Trace], traces: list[TraceIn], by_trace: dict[uuid.UUID, list[Span]]) -> None:
        for trace, tin in zip(persisted, traces, strict=True):
            spans = by_trace.get(trace.id, [])
            if not spans:
                if trace.end_time:
                    trace.duration_ms = _duration_ms(trace.start_time, trace.end_time)
                continue
            trace.span_count = len(spans)
            trace.error_count = sum(1 for s in spans if s.status == "error")
            trace.input_tokens = sum(s.input_tokens or 0 for s in spans)
            trace.output_tokens = sum(s.output_tokens or 0 for s in spans)
            trace.total_tokens = trace.input_tokens + trace.output_tokens
            trace.estimated_cost = sum((Decimal(s.estimated_cost or 0) for s in spans), Decimal(0))
            trace.start_time = min([trace.start_time, *(s.start_time for s in spans)])
            ends = [s.end_time for s in spans if s.end_time]
            if tin.end_time:
                ends.append(tin.end_time)
            trace.end_time = max(ends) if ends else trace.end_time
            trace.duration_ms = _duration_ms(trace.start_time, trace.end_time)
            if not tin.status:
                running = any(s.end_time is None for s in spans) and not trace.end_time
                trace.status = "error" if trace.error_count else ("running" if running else "ok")
            llm = [s for s in spans if s.model_identifier]
            if llm:
                main = max(llm, key=lambda s: (s.total_tokens or 0, -(s.start_time.timestamp())))
                trace.primary_model = main.model_identifier
                trace.primary_provider = main.provider
