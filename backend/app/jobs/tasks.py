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
    return {"deleted_traces": await sweep_retention()}


async def sweep_retention() -> int:
    """Delete traces older than each project's retention window. Returns the number of traces removed."""
    import logging

    from app.core.audit import record_audit
    from app.modules.projects.service import ProjectService

    deleted = 0
    async with get_sessionmaker()() as db:
        for project in (await db.scalars(select(Project))).all():
            n, cutoff = await ProjectService(db).apply_retention(project)
            if n:
                record_audit(db, action="project.retention_run", resource_type="project", resource_id=project.id,
                             organization_id=project.organization_id, project_id=project.id, actor_type="system",
                             metadata={"deleted": n, "cutoff": cutoff.isoformat(), "trigger": "schedule"})
                await db.commit()
                deleted += n
    if deleted:
        logging.getLogger("llminsight.retention").info("retention sweep", extra={"deleted_traces": deleted})
    return deleted
