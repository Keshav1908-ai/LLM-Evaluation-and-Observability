from __future__ import annotations

import csv
import io
import json
import uuid
from datetime import datetime
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.core.audit import audit_from_ctx
from app.core.config import get_settings
from app.core.deps import DbSession, ProjectContext, ProjectCtx, require
from app.core.errors import NotFoundError, ValidationAppError
from app.core.pagination import CursorPage
from app.core.permissions import Permission
from app.core.utils import resolve_time_window, to_float
from app.models import ModelPricing, Span, Trace, TraceNote, User
from app.modules.tracing.ingestion import TraceIngestionService
from app.modules.tracing.repository import SortField, TraceFilters, TraceRepository, self_times_ms
from app.modules.tracing.schemas import (
    IngestResult,
    NoteIn,
    NoteOut,
    SpanDetail,
    SpanSummary,
    TraceBatchIn,
    TraceDetail,
    TraceFacets,
    TraceIn,
    TraceSummary,
)

router = APIRouter(tags=["traces"])

Ingest = Annotated[ProjectContext, Depends(require(Permission.TRACES_WRITE))]


def trace_summary(t: Trace) -> TraceSummary:
    return TraceSummary(
        id=t.id, trace_identifier=t.trace_identifier, name=t.name, session_id=t.session_id, user_identifier=t.user_identifier,
        request_id=t.request_id, environment=t.environment, status=t.status, start_time=t.start_time, end_time=t.end_time,
        duration_ms=t.duration_ms, input_tokens=t.input_tokens, output_tokens=t.output_tokens, total_tokens=t.total_tokens,
        estimated_cost=float(t.estimated_cost or 0), primary_model=t.primary_model, primary_provider=t.primary_provider,
        span_count=t.span_count, error_count=t.error_count, tags=t.tags or [], source=t.source, is_demo=t.is_demo,
    )


def span_summary(s: Span, self_time: int | None = None) -> SpanSummary:
    return SpanSummary(
        id=s.id, span_identifier=s.span_identifier, parent_span_identifier=s.parent_span_identifier, parent_span_id=s.parent_span_id,
        name=s.name, type=s.type, provider=s.provider, model_identifier=s.model_identifier, start_time=s.start_time,
        end_time=s.end_time, duration_ms=s.duration_ms, time_to_first_token_ms=s.time_to_first_token_ms,
        input_tokens=s.input_tokens, output_tokens=s.output_tokens, total_tokens=s.total_tokens,
        estimated_cost=to_float(s.estimated_cost), status=s.status, level=s.level, self_time_ms=self_time,
        has_error=s.status == "error",
    )


def _check_batch(n: int) -> None:
    if n > get_settings().max_ingest_batch:
        raise ValidationAppError(f"Batch too large (max {get_settings().max_ingest_batch} traces)")


# ---------------------------------------------------------------- ingestion


@router.post("/traces", response_model=IngestResult, status_code=202)
async def ingest_trace(body: TraceIn, ctx: Ingest, db: DbSession) -> IngestResult:
    source = "sdk" if ctx.principal.kind == "api_key" else "rest"
    traces, stats = await TraceIngestionService(db, ctx.project, source=source).ingest([body])
    return IngestResult(accepted_traces=stats.traces, accepted_spans=stats.spans, trace_ids=[t.trace_identifier for t in traces], redactions=stats.redactions)


@router.post("/traces/batch", response_model=IngestResult, status_code=202)
async def ingest_batch(body: TraceBatchIn, ctx: Ingest, db: DbSession) -> IngestResult:
    _check_batch(len(body.traces))
    source = "sdk" if ctx.principal.kind == "api_key" else "rest"
    traces, stats = await TraceIngestionService(db, ctx.project, source=source).ingest(body.traces)
    return IngestResult(accepted_traces=stats.traces, accepted_spans=stats.spans, trace_ids=[t.trace_identifier for t in traces], redactions=stats.redactions)


# ---------------------------------------------------------------- queries


def trace_filters(
    range: Annotated[str | None, Query(description="1h | 24h | 7d | 30d | 90d")] = None,
    start: datetime | None = None,
    end: datetime | None = None,
    status: Annotated[list[str], Query()] = [],  # noqa: B006
    environment: Annotated[list[str], Query()] = [],  # noqa: B006
    model: Annotated[list[str], Query()] = [],  # noqa: B006
    provider: Annotated[list[str], Query()] = [],  # noqa: B006
    tag: Annotated[list[str], Query()] = [],  # noqa: B006
    session_id: str | None = None,
    min_latency_ms: int | None = Query(None, ge=0),
    max_latency_ms: int | None = Query(None, ge=0),
    min_cost: float | None = Query(None, ge=0),
    max_cost: float | None = Query(None, ge=0),
    min_tokens: int | None = Query(None, ge=0),
    max_tokens: int | None = Query(None, ge=0),
    q: str | None = Query(None, max_length=200, description="Search trace id, name, session/request/user id, span name"),
    source: str | None = None,
    prompt_version_id: uuid.UUID | None = None,
) -> TraceFilters:
    s, e = (None, None)
    if range or start or end:
        s, e = resolve_time_window(range, start, end)
    return TraceFilters(
        start=s, end=e, status=status, environment=environment, model=model, provider=provider, tags=tag,
        session_id=session_id, min_latency_ms=min_latency_ms, max_latency_ms=max_latency_ms, min_cost=min_cost,
        max_cost=max_cost, min_tokens=min_tokens, max_tokens=max_tokens, search=q, source=source,
        prompt_version_id=prompt_version_id,
    )


Filters = Annotated[TraceFilters, Depends(trace_filters)]


@router.get("/traces", response_model=CursorPage[TraceSummary])
async def list_traces(
    ctx: ProjectCtx,
    db: DbSession,
    filters: Filters,
    sort: SortField = "start_time",
    direction: Literal["asc", "desc"] = "desc",
    limit: int = Query(50, ge=1, le=200),
    cursor: str | None = None,
    include_total: bool = True,
) -> CursorPage[TraceSummary]:
    rows, next_cursor, total = await TraceRepository(db).list(
        ctx.project_id, filters, sort=sort, direction=direction, limit=limit, cursor=cursor, with_total=include_total and cursor is None
    )
    return CursorPage(items=[trace_summary(t) for t in rows], next_cursor=next_cursor, has_more=next_cursor is not None, total=total)


@router.get("/traces/facets", response_model=TraceFacets)
async def trace_facets(ctx: ProjectCtx, db: DbSession) -> TraceFacets:
    return TraceFacets(**await TraceRepository(db).facets(ctx.project_id))


@router.get("/traces/export")
async def export_traces(
    ctx: ProjectCtx, db: DbSession, filters: Filters, format: Literal["csv", "jsonl"] = "csv", limit: int = Query(5000, ge=1, le=50_000)
) -> StreamingResponse:
    rows, _, _ = await TraceRepository(db).list(ctx.project_id, filters, limit=limit)
    audit_from_ctx(db, ctx, "traces.export", "trace", None, count=len(rows), format=format)
    await db.commit()
    items = [trace_summary(t).model_dump(mode="json") for t in rows]
    if format == "jsonl":
        body = "\n".join(json.dumps(i) for i in items)
        media = "application/x-ndjson"
    else:
        buf = io.StringIO()
        fields = list(TraceSummary.model_fields)
        writer = csv.DictWriter(buf, fieldnames=fields)
        writer.writeheader()
        for i in items:
            writer.writerow({k: (";".join(v) if isinstance(v, list) else v) for k, v in i.items()})
        body = buf.getvalue()
        media = "text/csv"
    return StreamingResponse(
        iter([body]), media_type=media, headers={"Content-Disposition": f'attachment; filename="traces.{format}"'}
    )


@router.get("/traces/{trace_ref}", response_model=TraceDetail)
async def get_trace(trace_ref: str, ctx: ProjectCtx, db: DbSession) -> TraceDetail:
    repo = TraceRepository(db)
    trace = await repo.get(ctx.project_id, trace_ref)
    if trace is None:
        raise NotFoundError("Trace not found")
    spans = await repo.spans(trace.id)
    self_times = self_times_ms(spans)
    return TraceDetail(
        **trace_summary(trace).model_dump(),
        input=trace.input,
        output=trace.output,
        metadata=trace.metadata_ or {},
        prompt_version_id=trace.prompt_version_id,
        spans=[span_summary(s, self_times.get(s.id)) for s in spans],
    )


@router.get("/traces/{trace_ref}/spans", response_model=list[SpanSummary])
async def get_trace_spans(trace_ref: str, ctx: ProjectCtx, db: DbSession) -> list[SpanSummary]:
    repo = TraceRepository(db)
    trace = await repo.get(ctx.project_id, trace_ref)
    if trace is None:
        raise NotFoundError("Trace not found")
    spans = await repo.spans(trace.id)
    st = self_times_ms(spans)
    return [span_summary(s, st.get(s.id)) for s in spans]


@router.delete("/traces/{trace_ref}", status_code=204)
async def delete_trace(trace_ref: str, ctx: ProjectCtx, db: DbSession) -> Response:
    ctx.require(Permission.TRACES_DELETE)
    trace = await TraceRepository(db).get(ctx.project_id, trace_ref)
    if trace is None:
        raise NotFoundError("Trace not found")
    audit_from_ctx(db, ctx, "trace.delete", "trace", trace.id, trace_identifier=trace.trace_identifier)
    await db.delete(trace)
    await db.commit()
    return Response(status_code=204)


@router.get("/spans/{span_id}", response_model=SpanDetail)
async def get_span(span_id: uuid.UUID, ctx: ProjectCtx, db: DbSession) -> SpanDetail:
    span = await TraceRepository(db).span(ctx.project_id, span_id)
    if span is None:
        raise NotFoundError("Span not found")
    pricing = None
    if span.pricing_id:
        p = await db.get(ModelPricing, span.pricing_id)
        if p:
            pricing = {
                "model": p.model_identifier, "version": p.version, "input_price_per_million": float(p.input_price_per_million),
                "output_price_per_million": float(p.output_price_per_million), "currency": p.currency,
                "effective_at": p.effective_at.isoformat(), "source": p.source, "is_estimate": True,
            }
    return SpanDetail(
        **span_summary(span).model_dump(), trace_id=span.trace_id, input=span.input, output=span.output,
        error=span.error, metadata=span.metadata_ or {}, pricing=pricing,
    )


# ---------------------------------------------------------------- notes


@router.get("/traces/{trace_ref}/notes", response_model=list[NoteOut])
async def list_notes(trace_ref: str, ctx: ProjectCtx, db: DbSession) -> list[NoteOut]:
    trace = await TraceRepository(db).get(ctx.project_id, trace_ref)
    if trace is None:
        raise NotFoundError("Trace not found")
    rows = (
        await db.execute(
            select(TraceNote, User.email).outerjoin(User, User.id == TraceNote.author_id).where(TraceNote.trace_id == trace.id).order_by(TraceNote.created_at)
        )
    ).all()
    return [NoteOut(id=n.id, body=n.body, author_email=email, created_at=n.created_at) for n, email in rows]


@router.post("/traces/{trace_ref}/notes", response_model=NoteOut, status_code=201)
async def add_note(trace_ref: str, body: NoteIn, ctx: ProjectCtx, db: DbSession) -> NoteOut:
    ctx.require(Permission.TRACES_WRITE)
    trace = await TraceRepository(db).get(ctx.project_id, trace_ref)
    if trace is None:
        raise NotFoundError("Trace not found")
    note = TraceNote(trace_id=trace.id, author_id=ctx.principal.user_id, body=body.body)
    db.add(note)
    await db.commit()
    return NoteOut(id=note.id, body=note.body, author_email=ctx.principal.user.email if ctx.principal.user else None, created_at=note.created_at)
