"""Background task implementations. Each task is idempotent and safe to retry."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select

from app.core.database import get_sessionmaker
from app.jobs.queue import task
from app.models import AlertRule, Project


@task("evaluation.run")
async def run_evaluation(job_id: uuid.UUID, payload: dict[str, Any]) -> dict[str, Any]:
    from app.evaluation.engine import RunExecutor

    return await RunExecutor(uuid.UUID(payload["run_id"])).run()


@task("alerts.sweep")
async def alerts_sweep(job_id: uuid.UUID, payload: dict[str, Any]) -> dict[str, Any]:
    return {"fired": await sweep_all_alerts(payload.get("project_id"))}


async def sweep_all_alerts(project_id: str | None = None) -> int:
    from app.modules.alerts.service import AlertService

    fired = 0
    async with get_sessionmaker()() as db:
        q = select(AlertRule).where(AlertRule.enabled.is_(True))
        if project_id:
            q = q.where(AlertRule.project_id == uuid.UUID(project_id))
        rules = (await db.scalars(q)).all()
        svc = AlertService(db)
        for rule in rules:
            if await svc.evaluate_rule(rule):
                fired += 1
        await db.commit()
    return fired


@task("retention.sweep")
async def retention_sweep(job_id: uuid.UUID, payload: dict[str, Any]) -> dict[str, Any]:
    return await sweep_retention_all()


async def sweep_retention() -> int:
    """Run every retention policy. Returns the number of traces removed (kept for backwards compatibility)."""
    return (await sweep_retention_all())["deleted_traces"]


async def sweep_retention_all() -> dict[str, int]:
    """Apply per-project trace and evaluation retention, then the platform-wide notification and audit-log windows."""
    import logging

    from app.core.audit import record_audit
    from app.core.config import get_settings
    from app.modules.projects.service import ProjectService, apply_global_retention

    totals = {"deleted_traces": 0, "deleted_evaluation_runs": 0}
    async with get_sessionmaker()() as db:
        for project in (await db.scalars(select(Project))).all():
            svc = ProjectService(db)
            n, cutoff = await svc.apply_retention(project)
            runs = await svc.apply_evaluation_retention(project)
            if n or runs:
                record_audit(db, action="project.retention_run", resource_type="project", resource_id=project.id,
                             organization_id=project.organization_id, project_id=project.id, actor_type="system",
                             metadata={"deleted": n, "deleted_evaluation_runs": runs, "cutoff": cutoff.isoformat(), "trigger": "schedule"})
                await db.commit()
                totals["deleted_traces"] += n
                totals["deleted_evaluation_runs"] += runs
        s = get_settings()
        totals.update(await apply_global_retention(db, s.notification_retention_days, s.audit_log_retention_days))
    if any(totals.values()):
        logging.getLogger("llminsight.retention").info("retention sweep", extra=totals)
    return totals
