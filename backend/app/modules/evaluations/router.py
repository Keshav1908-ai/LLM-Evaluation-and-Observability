from __future__ import annotations

import csv
import io
import json
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select

from app.core.audit import audit_from_ctx
from app.core.database import utcnow
from app.core.deps import DbSession, ProjectContext, ProjectCtx, require
from app.core.pagination import Page
from app.core.permissions import Permission
from app.evaluation.engine import JUDGE_METRIC
from app.evaluation.registry import REGISTRY
from app.models import DatasetRecord, DatasetVersion, EvaluationResult, EvaluationRun
from app.modules.evaluations.schemas import EvaluationCreate, EvaluationDetail, EvaluationOut, ProgressOut, ResultOut
from app.modules.evaluations.service import EvaluationService, to_out

router = APIRouter(tags=["evaluations"])

Run = Annotated[ProjectContext, Depends(require(Permission.EVALS_RUN))]


@router.get("/metrics")
async def metric_catalog() -> list[dict]:
    """Available evaluators with family, version, inputs, defaults. All scores are normalized to 0–1."""
    items = [spec.describe() for spec in REGISTRY.values()]
    items.append({
        "name": JUDGE_METRIC, "family": "judge", "version": "judge-1.0.0",
        "description": "LLM-as-a-judge (1–5 rubric normalized to 0–1). Scores are estimates, not ground truth.",
        "requires": [], "default_params": {}, "default_threshold": 0.5, "needs_judge": True, "custom": False,
    })
    return sorted(items, key=lambda i: (i["family"], i["name"]))


@router.post("/evaluations", response_model=EvaluationDetail, status_code=202)
async def create_evaluation(body: EvaluationCreate, ctx: Run, db: DbSession) -> EvaluationDetail:
    svc = EvaluationService(db)
    run = await svc.create(ctx.project_id, ctx.principal.user_id, body)
    audit_from_ctx(db, ctx, "evaluation.create", "evaluation_run", run.id, name=run.name)
    await db.commit()
    await svc.enqueue(run)
    await db.commit()
    return EvaluationDetail(**(await to_out(db, run)).model_dump(), configuration=run.configuration, summary=run.summary or {}, regression=run.regression)


@router.get("/evaluations", response_model=Page[EvaluationOut])
async def list_evaluations(
    ctx: ProjectCtx,
    db: DbSession,
    q: str | None = None,
    status: str | None = None,
    experiment_id: uuid.UUID | None = None,
    dataset_id: uuid.UUID | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=100),
) -> Page[EvaluationOut]:
    stmt = select(EvaluationRun).where(EvaluationRun.project_id == ctx.project_id)
    if q:
        stmt = stmt.where(func.lower(EvaluationRun.name).like(f"%{q.lower()}%"))
    if status:
        stmt = stmt.where(EvaluationRun.status == status)
    if experiment_id:
        stmt = stmt.where(EvaluationRun.experiment_id == experiment_id)
    if dataset_id:
        stmt = stmt.where(EvaluationRun.dataset_version_id.in_(select(DatasetVersion.id).where(DatasetVersion.dataset_id == dataset_id)))
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = (await db.scalars(stmt.order_by(EvaluationRun.created_at.desc()).offset((page - 1) * page_size).limit(page_size))).all()
    items = [await to_out(db, r) for r in rows]
    return Page(items=items, total=total, page=page, page_size=page_size)


@router.get("/evaluations/{run_id}", response_model=EvaluationDetail)
async def get_evaluation(run_id: uuid.UUID, ctx: ProjectCtx, db: DbSession) -> EvaluationDetail:
    run = await EvaluationService(db).get(ctx.project_id, run_id)
    summary = run.summary or {}
    if run.status in ("running", "queued") or not summary:
        from app.evaluation.engine import build_summary

        summary = await build_summary(db, run)  # live partial summary while running
    return EvaluationDetail(**(await to_out(db, run)).model_dump(), configuration=run.configuration, summary=summary, regression=run.regression)


@router.get("/evaluations/{run_id}/progress", response_model=ProgressOut)
async def progress(run_id: uuid.UUID, ctx: ProjectCtx, db: DbSession) -> ProgressOut:
    run = await EvaluationService(db).get(ctx.project_id, run_id)
    done = run.completed_items + run.failed_items
    total = max(run.total_items, done)
    elapsed = None
    eta = None
    if run.started_at:
        end = run.completed_at or utcnow()
        elapsed = (end - run.started_at).total_seconds()
        if done and run.status == "running":
            eta = elapsed / done * (total - done)
    return ProgressOut(
        status=run.status, total=total, completed=run.completed_items, failed=run.failed_items, pending=max(0, total - done),
        percent=round(done / total * 100, 1) if total else 0.0, elapsed_seconds=elapsed, eta_seconds=eta,
    )


def _result_out(r: EvaluationResult, rec: DatasetRecord, labels: dict[str, str], full: bool) -> ResultOut:
    return ResultOut(
        id=r.id, dataset_record_id=r.dataset_record_id, record_index=rec.index, record_key=rec.record_key, input=rec.input,
        expected_output=rec.expected_output, reference_context=rec.reference_context or [], variant_key=r.variant_key,
        variant_label=labels.get(r.variant_key), provider=r.provider, model_identifier=r.model_identifier, actual_output=r.actual_output,
        metric_results=r.metric_results or {}, weighted_score=float(r.weighted_score) if r.weighted_score is not None else None,
        execution_latency_ms=r.execution_latency_ms, time_to_first_token_ms=r.time_to_first_token_ms, input_tokens=r.input_tokens,
        output_tokens=r.output_tokens, estimated_cost=float(r.estimated_cost) if r.estimated_cost is not None else None,
        status=r.status, error_details=r.error_details, rendered_messages=r.rendered_messages if full else None,
    )


@router.get("/evaluations/{run_id}/results", response_model=Page[ResultOut])
async def results(
    run_id: uuid.UUID,
    ctx: ProjectCtx,
    db: DbSession,
    variant_key: str | None = None,
    status: Literal["completed", "failed"] | None = None,
    failing_metric: str | None = Query(None, description="Only results where this metric did not pass"),
    sort: Literal["index", "score", "latency", "cost"] = "index",
    sort_metric: str | None = None,
    direction: Literal["asc", "desc"] = "asc",
    q: str | None = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(25, ge=1, le=200),
    include_messages: bool = False,
) -> Page[ResultOut]:
    run = await EvaluationService(db).get(ctx.project_id, run_id)
    labels = {v["key"]: v.get("label") for v in (run.configuration or {}).get("variants", [])}
    stmt = (
        select(EvaluationResult, DatasetRecord)
        .join(DatasetRecord, DatasetRecord.id == EvaluationResult.dataset_record_id)
        .where(EvaluationResult.evaluation_run_id == run.id)
    )
    if variant_key:
        stmt = stmt.where(EvaluationResult.variant_key == variant_key)
    if status:
        stmt = stmt.where(EvaluationResult.status == status)
    if q:
        stmt = stmt.where(func.lower(func.coalesce(EvaluationResult.actual_output, "")).like(f"%{q.lower()}%"))
    rows = list((await db.execute(stmt)).all())

    if failing_metric:
        rows = [(r, d) for r, d in rows if (r.metric_results or {}).get(failing_metric, {}).get("passed") is False]

    def score_of(r: EvaluationResult) -> float:
        if sort_metric:
            s = (r.metric_results or {}).get(sort_metric, {}).get("score")
            return float(s) if s is not None else -1.0
        if r.weighted_score is not None:
            return float(r.weighted_score)
        scores = [m.get("score") for m in (r.metric_results or {}).values() if m.get("score") is not None]
        return sum(scores) / len(scores) if scores else -1.0

    keyfn = {
        "index": lambda t: (t[1].index, t[0].variant_key),
        "score": lambda t: score_of(t[0]),
        "latency": lambda t: t[0].execution_latency_ms if t[0].execution_latency_ms is not None else -1,
        "cost": lambda t: float(t[0].estimated_cost) if t[0].estimated_cost is not None else -1.0,
    }[sort]
    rows.sort(key=keyfn, reverse=direction == "desc")
    total = len(rows)
    sl = rows[(page - 1) * page_size : page * page_size]
    return Page(items=[_result_out(r, d, labels, include_messages) for r, d in sl], total=total, page=page, page_size=page_size)


@router.post("/evaluations/{run_id}/cancel", response_model=EvaluationOut)
async def cancel(run_id: uuid.UUID, ctx: Run, db: DbSession) -> EvaluationOut:
    svc = EvaluationService(db)
    run = await svc.cancel(await svc.get(ctx.project_id, run_id))
    audit_from_ctx(db, ctx, "evaluation.cancel", "evaluation_run", run.id)
    await db.commit()
    return await to_out(db, run)


@router.post("/evaluations/{run_id}/retry-failed", response_model=EvaluationOut)
async def retry_failed(run_id: uuid.UUID, ctx: Run, db: DbSession) -> EvaluationOut:
    svc = EvaluationService(db)
    run = await svc.get(ctx.project_id, run_id)
    n = await svc.retry_failed(run)
    audit_from_ctx(db, ctx, "evaluation.retry_failed", "evaluation_run", run.id, items=n)
    await db.commit()
    await db.refresh(run)
    await svc.enqueue(run)
    await db.commit()
    return await to_out(db, run)


@router.delete("/evaluations/{run_id}", status_code=204)
async def delete_run(run_id: uuid.UUID, ctx: Run, db: DbSession) -> None:
    svc = EvaluationService(db)
    run = await svc.get(ctx.project_id, run_id)
    if run.status in ("queued", "running"):
        from app.core.errors import ValidationAppError

        raise ValidationAppError("Cancel the run before deleting it")
    audit_from_ctx(db, ctx, "evaluation.delete", "evaluation_run", run.id, name=run.name)
    await db.delete(run)
    await db.commit()


@router.get("/evaluations/{run_id}/export")
async def export_results(run_id: uuid.UUID, ctx: ProjectCtx, db: DbSession, format: Literal["csv", "json"] = "csv") -> StreamingResponse:
    run = await EvaluationService(db).get(ctx.project_id, run_id)
    labels = {v["key"]: v.get("label") for v in (run.configuration or {}).get("variants", [])}
    rows = (
        await db.execute(
            select(EvaluationResult, DatasetRecord)
            .join(DatasetRecord, DatasetRecord.id == EvaluationResult.dataset_record_id)
            .where(EvaluationResult.evaluation_run_id == run.id)
            .order_by(DatasetRecord.index)
        )
    ).all()
    items = [_result_out(r, d, labels, False).model_dump(mode="json") for r, d in rows]
    audit_from_ctx(db, ctx, "evaluation.export", "evaluation_run", run.id, format=format)
    await db.commit()
    if format == "json":
        body = json.dumps({
            "run": {"id": str(run.id), "name": run.name, "status": run.status, "is_simulated": run.is_simulated,
                    "configuration": run.configuration, "summary": run.summary, "regression": run.regression},
            "results": items,
        }, default=str, indent=2)
        media = "application/json"
    else:
        metric_names = [m["name"] for m in (run.configuration or {}).get("metrics", [])]
        buf = io.StringIO()
        fields = ["record_index", "record_key", "variant_label", "model_identifier", "status", "input", "expected_output", "actual_output",
                  "execution_latency_ms", "input_tokens", "output_tokens", "estimated_cost", "weighted_score"] + [f"metric:{m}" for m in metric_names]
        w = csv.DictWriter(buf, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        for i in items:
            row = {k: i.get(k) for k in fields}
            row["input"] = i["input"] if isinstance(i["input"], str) else json.dumps(i["input"])
            for m in metric_names:
                row[f"metric:{m}"] = (i["metric_results"].get(m) or {}).get("score")
            w.writerow(row)
        body = buf.getvalue()
        media = "text/csv"
    return StreamingResponse(iter([body]), media_type=media, headers={"Content-Disposition": f'attachment; filename="evaluation-{run.id}.{format}"'})
