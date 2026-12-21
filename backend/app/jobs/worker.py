"""ARQ worker entrypoint: `arq app.jobs.worker.WorkerSettings` (requires REDIS_URL)."""

from __future__ import annotations

import uuid
from typing import Any

from arq import cron
from arq.connections import RedisSettings

from app.core.config import get_settings
from app.core.database import init_engine
from app.core.logging import configure_logging
from app.evaluation.registry import load_plugins
from app.jobs.queue import execute_job


async def startup(ctx: dict[str, Any]) -> None:
    s = get_settings()
    configure_logging(s.log_level, s.log_json)
    init_engine()
    load_plugins()


async def run_job(ctx: dict[str, Any], job_id: str) -> None:
    await execute_job(uuid.UUID(job_id))


async def sweep_alerts(ctx: dict[str, Any]) -> None:
    from app.jobs.tasks import sweep_all_alerts

    await sweep_all_alerts()


async def sweep_retention(ctx: dict[str, Any]) -> None:
    from app.jobs.tasks import sweep_retention as run

    await run()


class WorkerSettings:
    functions = [run_job]
    cron_jobs = [
        cron(sweep_alerts, second={0}, run_at_startup=False),
        cron(sweep_retention, minute={17}, second={0}, run_at_startup=False),  # hourly
    ]
    on_startup = startup
    redis_settings = RedisSettings.from_dsn(get_settings().redis_url or "redis://localhost:6379/0")
    max_jobs = 10
    job_timeout = 3600
