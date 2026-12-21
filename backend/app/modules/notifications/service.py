from __future__ import annotations

import uuid

from app.core.database import get_sessionmaker
from app.models import EvaluationRun, Notification


async def notify_run_finished(run_id: uuid.UUID) -> None:
    async with get_sessionmaker()() as db:
        run = await db.get(EvaluationRun, run_id)
        if run is None or run.created_by is None:
            return
        regressed = bool(run.regression and run.regression.get("regressed"))
        severity = "critical" if run.status == "failed" else "warning" if regressed or run.failed_items else "info"
        body = f"{run.completed_items} completed, {run.failed_items} failed"
        if regressed:
            body += f" · regression in {', '.join(run.regression.get('regressed_metrics', []))}"
        if run.is_simulated:
            body += " · simulated (mock provider)"
        db.add(
            Notification(
                user_id=run.created_by, project_id=run.project_id, kind="evaluation", severity=severity,
                title=f"Evaluation {run.status}: {run.name}", body=body, link=f"/evaluations/{run.id}",
            )
        )
        await db.commit()
