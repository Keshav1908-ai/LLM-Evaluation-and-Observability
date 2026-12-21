"""Global search (powers the Cmd/Ctrl+K palette)."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query
from sqlalchemy import func, or_, select

from app.core.deps import DbSession, ProjectCtx
from app.models import Dataset, EvaluationRun, Experiment, Prompt, Trace

router = APIRouter(prefix="/search", tags=["search"])


@router.get("")
async def search(ctx: ProjectCtx, db: DbSession, q: str = Query(min_length=1, max_length=200), limit: int = Query(5, ge=1, le=20)) -> dict[str, list[dict[str, Any]]]:
    like = f"%{q.lower()}%"
    pid = ctx.project_id
    traces = (
        await db.scalars(
            select(Trace)
            .where(Trace.project_id == pid, or_(Trace.trace_identifier == q, Trace.session_id == q, Trace.request_id == q, func.lower(Trace.name).like(like)))
            .order_by(Trace.start_time.desc())
            .limit(limit)
        )
    ).all()
    prompts = (await db.scalars(select(Prompt).where(Prompt.project_id == pid, func.lower(Prompt.name).like(like)).limit(limit))).all()
    datasets = (await db.scalars(select(Dataset).where(Dataset.project_id == pid, func.lower(Dataset.name).like(like)).limit(limit))).all()
    experiments = (await db.scalars(select(Experiment).where(Experiment.project_id == pid, func.lower(Experiment.name).like(like)).limit(limit))).all()
    runs = (await db.scalars(select(EvaluationRun).where(EvaluationRun.project_id == pid, func.lower(EvaluationRun.name).like(like)).order_by(EvaluationRun.created_at.desc()).limit(limit))).all()
    return {
        "traces": [{"id": str(t.id), "title": t.name, "subtitle": f"{t.trace_identifier[:12]} · {t.status} · {t.duration_ms or 0} ms", "href": f"/traces/{t.id}"} for t in traces],
        "prompts": [{"id": str(p.id), "title": p.name, "subtitle": f"v{p.latest_version_number}", "href": f"/prompts/{p.id}"} for p in prompts],
        "datasets": [{"id": str(d.id), "title": d.name, "subtitle": f"v{d.latest_version_number}", "href": f"/datasets/{d.id}"} for d in datasets],
        "experiments": [{"id": str(e.id), "title": e.name, "subtitle": "experiment", "href": f"/experiments/{e.id}"} for e in experiments],
        "evaluations": [{"id": str(r.id), "title": r.name, "subtitle": r.status, "href": f"/evaluations/{r.id}"} for r in runs],
    }
