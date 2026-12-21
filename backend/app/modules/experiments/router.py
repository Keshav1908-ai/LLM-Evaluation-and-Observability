from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from app.core.audit import audit_from_ctx
from app.core.deps import DbSession, ProjectContext, ProjectCtx, require
from app.core.errors import NotFoundError, ValidationAppError
from app.core.pagination import Page
from app.core.permissions import Permission
from app.models import DatasetRecord, EvaluationResult, EvaluationRun, Experiment, User
from app.modules.evaluations.schemas import EvaluationCreate, EvaluationOut
from app.modules.evaluations.service import EvaluationService, to_out

router = APIRouter(tags=["experiments"])

Write = Annotated[ProjectContext, Depends(require(Permission.EXPERIMENTS_WRITE))]


class ExperimentConfig(BaseModel):
    """Same shape as an evaluation request minus name/experiment."""

    dataset_id: uuid.UUID
    dataset_version: int | None = None
    prompt_version_ids: list[uuid.UUID] = []
    targets: list[dict[str, Any]] = Field(min_length=1)
    metrics: list[dict[str, Any]] = Field(min_length=1)
    judge: dict[str, Any] | None = None
    concurrency: int = 4
    max_records: int | None = None
    regression: dict[str, Any] = {}


class ExperimentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160)
    description: str = Field(default="", max_length=5000)
    tags: list[str] = []
    configuration: ExperimentConfig
    run_now: bool = True


class ExperimentUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=160)
    description: str | None = Field(default=None, max_length=5000)
    baseline_run_id: uuid.UUID | None = None


class RerunRequest(BaseModel):
    prompt_version_ids: list[uuid.UUID] | None = None
    targets: list[dict[str, Any]] | None = None
    dataset_version: int | None = None
    use_previous_as_baseline: bool = True


class ExperimentOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    tags: list[str]
    configuration: dict[str, Any]
    baseline_run_id: uuid.UUID | None
    run_count: int
    latest_run: EvaluationOut | None
    created_by_email: str | None
    created_at: datetime
    updated_at: datetime


class ExperimentDetail(ExperimentOut):
    runs: list[EvaluationOut]


async def _get(db: DbSession, project_id: uuid.UUID, exp_id: uuid.UUID) -> Experiment:
    exp = await db.get(Experiment, exp_id)
    if exp is None or exp.project_id != project_id:
        raise NotFoundError("Experiment not found")
    return exp


async def _runs(db: DbSession, exp: Experiment) -> list[EvaluationRun]:
    return list((await db.scalars(select(EvaluationRun).where(EvaluationRun.experiment_id == exp.id).order_by(EvaluationRun.created_at.desc()))).all())


async def _out(db: DbSession, exp: Experiment, runs: list[EvaluationRun] | None = None) -> ExperimentOut:
    runs = runs if runs is not None else await _runs(db, exp)
    email = None
    if exp.created_by:
        u = await db.get(User, exp.created_by)
        email = u.email if u else None
    return ExperimentOut(
        id=exp.id, name=exp.name, description=exp.description, tags=exp.tags or [], configuration=exp.configuration or {},
        baseline_run_id=exp.baseline_run_id, run_count=len(runs), latest_run=await to_out(db, runs[0]) if runs else None,
        created_by_email=email, created_at=exp.created_at, updated_at=exp.updated_at,
    )


async def _launch(db: DbSession, ctx: ProjectContext, exp: Experiment, cfg: dict[str, Any], baseline: uuid.UUID | None) -> EvaluationRun:
    count = await db.scalar(select(func.count(EvaluationRun.id)).where(EvaluationRun.experiment_id == exp.id)) or 0
    body = EvaluationCreate(name=f"{exp.name} · run {count + 1}", experiment_id=exp.id, baseline_run_id=baseline, **cfg)
    svc = EvaluationService(db)
    run = await svc.create(ctx.project_id, ctx.principal.user_id, body)
    await db.commit()
    await svc.enqueue(run)
    await db.commit()
    return run


@router.get("/experiments", response_model=Page[ExperimentOut])
async def list_experiments(
    ctx: ProjectCtx, db: DbSession, q: str | None = None, page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100)
) -> Page[ExperimentOut]:
    stmt = select(Experiment).where(Experiment.project_id == ctx.project_id)
    if q:
        stmt = stmt.where(func.lower(Experiment.name).like(f"%{q.lower()}%"))
    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = (await db.scalars(stmt.order_by(Experiment.created_at.desc()).offset((page - 1) * page_size).limit(page_size))).all()
    return Page(items=[await _out(db, e) for e in rows], total=total, page=page, page_size=page_size)


@router.post("/experiments", response_model=ExperimentDetail, status_code=201)
async def create_experiment(body: ExperimentCreate, ctx: Write, db: DbSession) -> ExperimentDetail:
    cfg = body.configuration.model_dump(mode="json")
    # Validate the configuration up front by building it (raises on invalid references).
    await EvaluationService(db).build_configuration(ctx.project_id, EvaluationCreate(name="validation", **body.configuration.model_dump()))
    exp = Experiment(project_id=ctx.project_id, name=body.name, description=body.description, tags=body.tags, configuration=cfg, created_by=ctx.principal.user_id)
    db.add(exp)
    await db.flush()
    audit_from_ctx(db, ctx, "experiment.create", "experiment", exp.id, name=exp.name)
    await db.commit()
    runs = []
    if body.run_now and ctx.principal.user is not None:
        ctx.require(Permission.EVALS_RUN)
        runs.append(await _launch(db, ctx, exp, cfg, None))
    out = await _out(db, exp, runs)
    return ExperimentDetail(**out.model_dump(), runs=[await to_out(db, r) for r in runs])


@router.get("/experiments/{exp_id}", response_model=ExperimentDetail)
async def get_experiment(exp_id: uuid.UUID, ctx: ProjectCtx, db: DbSession) -> ExperimentDetail:
    exp = await _get(db, ctx.project_id, exp_id)
    runs = await _runs(db, exp)
    out = await _out(db, exp, runs)
    return ExperimentDetail(**out.model_dump(), runs=[await to_out(db, r) for r in runs])


@router.patch("/experiments/{exp_id}", response_model=ExperimentOut)
async def update_experiment(exp_id: uuid.UUID, body: ExperimentUpdate, ctx: Write, db: DbSession) -> ExperimentOut:
    exp = await _get(db, ctx.project_id, exp_id)
    if body.name is not None:
        exp.name = body.name
    if body.description is not None:
        exp.description = body.description
    if body.baseline_run_id is not None:
        run = await EvaluationService(db).get(ctx.project_id, body.baseline_run_id)
        if run.experiment_id != exp.id:
            raise ValidationAppError("Baseline run must belong to this experiment")
        exp.baseline_run_id = run.id
    await db.commit()
    return await _out(db, exp)


@router.delete("/experiments/{exp_id}", status_code=204)
async def delete_experiment(exp_id: uuid.UUID, ctx: Write, db: DbSession) -> Response:
    exp = await _get(db, ctx.project_id, exp_id)
    audit_from_ctx(db, ctx, "experiment.delete", "experiment", exp.id, name=exp.name)
    exp.baseline_run_id = None
    await db.flush()
    await db.delete(exp)
    await db.commit()
    return Response(status_code=204)


@router.post("/experiments/{exp_id}/runs", response_model=EvaluationOut, status_code=202)
async def rerun(exp_id: uuid.UUID, body: RerunRequest, ctx: Write, db: DbSession) -> EvaluationOut:
    ctx.require(Permission.EVALS_RUN)
    exp = await _get(db, ctx.project_id, exp_id)
    cfg = dict(exp.configuration or {})
    if body.prompt_version_ids is not None:
        cfg["prompt_version_ids"] = [str(x) for x in body.prompt_version_ids]
    if body.targets is not None:
        cfg["targets"] = body.targets
    if body.dataset_version is not None:
        cfg["dataset_version"] = body.dataset_version
    baseline = exp.baseline_run_id
    if baseline is None and body.use_previous_as_baseline:
        baseline = await db.scalar(
            select(EvaluationRun.id).where(EvaluationRun.experiment_id == exp.id, EvaluationRun.status == "completed").order_by(EvaluationRun.created_at.desc()).limit(1)
        )
    run = await _launch(db, ctx, exp, cfg, baseline)
    return await to_out(db, run)


@router.get("/experiments/{exp_id}/compare")
async def compare(exp_id: uuid.UUID, ctx: ProjectCtx, db: DbSession, run_ids: Annotated[list[uuid.UUID], Query()] = []) -> dict[str, Any]:  # noqa: B006
    """Comparative table (run × variant) and historical metric series across the experiment's runs."""
    exp = await _get(db, ctx.project_id, exp_id)
    runs = [r for r in await _runs(db, exp) if r.status == "completed" and (not run_ids or r.id in run_ids)]
    rows = []
    history: list[dict[str, Any]] = []
    for run in sorted(runs, key=lambda r: r.created_at):
        point: dict[str, Any] = {"run_id": str(run.id), "run_name": run.name, "created_at": run.created_at.isoformat()}
        for key, v in ((run.summary or {}).get("variants") or {}).items():
            metrics = {n: m.get("mean") for n, m in v["metrics"].items()}
            rows.append({
                "run_id": str(run.id), "run_name": run.name, "created_at": run.created_at.isoformat(), "variant_key": key,
                "label": v.get("label"), "model": v.get("model"), "provider": v.get("provider"), "metrics": metrics,
                "pass_rates": {n: m.get("pass_rate") for n, m in v["metrics"].items()},
                "latency_p50": v["latency_ms"]["p50"], "latency_p95": v["latency_ms"]["p95"],
                "input_tokens": v["tokens"]["input_total"], "output_tokens": v["tokens"]["output_total"],
                "cost_total": v["cost"]["total"], "failure_rate": v["failure_rate"], "weighted_score": v.get("weighted_score"),
                "is_simulated": run.is_simulated, "regressed": (run.regression or {}).get("regressed"),
            })
            for n, mean in metrics.items():
                point[f"{v.get('label')}::{n}"] = mean
        history.append(point)
    metric_names = sorted({m for r in rows for m in r["metrics"]})
    return {"experiment_id": str(exp.id), "metrics": metric_names, "rows": rows, "history": history, "baseline_run_id": str(exp.baseline_run_id) if exp.baseline_run_id else None}


@router.get("/evaluations/{run_id}/record-comparison")
async def record_comparison(
    run_id: uuid.UUID, ctx: ProjectCtx, db: DbSession, metric: str | None = None, only_disagreements: bool = False,
    page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100),
) -> dict[str, Any]:
    """Side-by-side outputs of every variant for each record (model / prompt comparison)."""
    run = await EvaluationService(db).get(ctx.project_id, run_id)
    variants = [{"key": v["key"], "label": v.get("label"), "model": v.get("model")} for v in run.configuration.get("variants", [])]
    rows = (
        await db.execute(
            select(EvaluationResult, DatasetRecord)
            .join(DatasetRecord, DatasetRecord.id == EvaluationResult.dataset_record_id)
            .where(EvaluationResult.evaluation_run_id == run.id)
            .order_by(DatasetRecord.index)
        )
    ).all()
    metric = metric or (run.configuration.get("metrics") or [{}])[0].get("name")
    records: dict[uuid.UUID, dict[str, Any]] = {}
    for res, rec in rows:
        entry = records.setdefault(rec.id, {"record_id": str(rec.id), "index": rec.index, "input": rec.input, "expected_output": rec.expected_output, "outputs": {}})
        m = (res.metric_results or {}).get(metric or "", {})
        entry["outputs"][res.variant_key] = {
            "output": res.actual_output, "status": res.status, "score": m.get("score"), "passed": m.get("passed"),
            "explanation": m.get("explanation"), "latency_ms": res.execution_latency_ms,
            "cost": float(res.estimated_cost) if res.estimated_cost is not None else None, "error": res.error_details,
        }
    items = sorted(records.values(), key=lambda e: e["index"])
    if only_disagreements:
        items = [e for e in items if len({o["passed"] for o in e["outputs"].values()}) > 1]
    total = len(items)
    return {"metric": metric, "variants": variants, "total": total, "page": page, "page_size": page_size,
            "items": items[(page - 1) * page_size : page * page_size]}
