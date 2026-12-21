"""Background task implementations. Each task is idempotent and safe to retry."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select

from app.core.database import get_sessionmaker
from app.jobs.queue import task
from app.models import AlertRule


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
