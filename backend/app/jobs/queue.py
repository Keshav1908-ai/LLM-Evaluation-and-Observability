"""Job queue abstraction.

* InlineQueue  - asyncio tasks in the API process (zero infrastructure; used in dev/tests).
* ArqQueue     - Redis + ARQ worker process (`arq app.jobs.worker.WorkerSettings`).

Both persist a `jobs` row and execute through `execute_job`, which handles status, attempts, retries with
exponential backoff and error capture. Task functions must be idempotent.
"""

from __future__ import annotations

import abc
import asyncio
import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from sqlalchemy import select

from app.core.config import get_settings
from app.core.database import get_sessionmaker, utcnow
from app.models import Job

logger = logging.getLogger("llminsight.jobs")

TaskFn = Callable[[uuid.UUID, dict[str, Any]], Awaitable[dict[str, Any] | None]]
TASKS: dict[str, TaskFn] = {}


def task(name: str) -> Callable[[TaskFn], TaskFn]:
    def wrap(fn: TaskFn) -> TaskFn:
        TASKS[name] = fn
        return fn

    return wrap


async def execute_job(job_id: uuid.UUID) -> None:
    """Run one job to completion (with in-process retries). Safe to call more than once."""
    import app.jobs.tasks  # noqa: F401  (register tasks)

    sm = get_sessionmaker()
    while True:
        async with sm() as db:
            job = await db.get(Job, job_id)
            if job is None or job.status in ("succeeded", "failed"):
                return
            job.status = "running"
            job.attempts += 1
            job.started_at = job.started_at or utcnow()
            attempt, max_attempts, job_type, payload = job.attempts, job.max_attempts, job.type, dict(job.payload or {})
            await db.commit()
        fn = TASKS.get(job_type)
        try:
            if fn is None:
                raise RuntimeError(f"Unknown job type '{job_type}'")
            result = await fn(job_id, payload)
        except Exception as exc:  # noqa: BLE001
            logger.exception("job failed", extra={"job_id": str(job_id), "type": job_type, "attempt": attempt})
            async with sm() as db:
                job = await db.get(Job, job_id)
                assert job is not None
                job.error = f"{exc.__class__.__name__}: {exc}"[:4000]
                if attempt >= max_attempts:
                    job.status = "failed"
                    job.finished_at = utcnow()
                    await db.commit()
                    return
                job.status = "queued"
                await db.commit()
            await asyncio.sleep(min(30.0, 0.5 * 2 ** (attempt - 1)))
            continue
        async with sm() as db:
            job = await db.get(Job, job_id)
            assert job is not None
            job.status = "succeeded"
            job.progress = 1
            job.result = result or {}
            job.error = None
            job.finished_at = utcnow()
            await db.commit()
        return


class JobQueue(abc.ABC):
    backend = "base"

    async def enqueue(self, job_type: str, payload: dict[str, Any], project_id: uuid.UUID | None = None, max_attempts: int = 3) -> uuid.UUID:
        async with get_sessionmaker()() as db:
            job = Job(type=job_type, payload=payload, project_id=project_id, max_attempts=max_attempts)
            db.add(job)
            await db.commit()
            job_id = job.id
        await self._dispatch(job_id)
        return job_id

    @abc.abstractmethod
    async def _dispatch(self, job_id: uuid.UUID) -> None: ...

    async def start(self) -> None:  # noqa: B027
        pass

    async def stop(self) -> None:  # noqa: B027
        pass

    async def status(self) -> str:
        return "ok"


class InlineQueue(JobQueue):
    backend = "inline"

    def __init__(self, run_scheduler: bool = True) -> None:
        self._tasks: set[asyncio.Task[None]] = set()
        self._scheduler: asyncio.Task[None] | None = None
        self._run_scheduler = run_scheduler

    async def _dispatch(self, job_id: uuid.UUID) -> None:
        t = asyncio.create_task(execute_job(job_id))
        self._tasks.add(t)
        t.add_done_callback(self._tasks.discard)

    async def start(self) -> None:
        await recover_interrupted_jobs(self)
        if self._run_scheduler:
            self._scheduler = asyncio.create_task(self._periodic())

    async def _periodic(self) -> None:
        from app.jobs.tasks import sweep_all_alerts, sweep_retention

        s = get_settings()
        interval, retention_every = s.alert_sweep_interval_seconds, s.retention_sweep_interval_seconds
        since_retention = 0.0
        while True:
            await asyncio.sleep(interval)
            try:
                await sweep_all_alerts()
            except Exception:  # noqa: BLE001
                logger.exception("alert sweep failed")
            since_retention += interval
            if since_retention >= retention_every:
                since_retention = 0.0
                try:
                    await sweep_retention()
                except Exception:  # noqa: BLE001
                    logger.exception("retention sweep failed")

    async def drain(self, timeout: float = 60) -> None:
        """Wait for all in-flight jobs (tests)."""
        deadline = asyncio.get_event_loop().time() + timeout
        while self._tasks:
            remaining = deadline - asyncio.get_event_loop().time()
            if remaining <= 0:
                raise TimeoutError("jobs did not finish")
            await asyncio.wait(set(self._tasks), timeout=remaining)

    async def stop(self) -> None:
        if self._scheduler:
            self._scheduler.cancel()
        for t in list(self._tasks):
            t.cancel()

    async def status(self) -> str:
        return f"inline ({len(self._tasks)} running)"


class ArqQueue(JobQueue):
    backend = "arq"

    def __init__(self, redis_url: str) -> None:
        self.redis_url = redis_url
        self._pool: Any = None

    async def start(self) -> None:
        from arq import create_pool
        from arq.connections import RedisSettings

        self._pool = await create_pool(RedisSettings.from_dsn(self.redis_url))

    async def _dispatch(self, job_id: uuid.UUID) -> None:
        await self._pool.enqueue_job("run_job", str(job_id), _job_id=f"job:{job_id}")

    async def stop(self) -> None:
        if self._pool is not None:
            await self._pool.aclose()

    async def status(self) -> str:
        try:
            await self._pool.ping()
            return "arq (redis ok)"
        except Exception as exc:  # noqa: BLE001
            return f"arq (redis error: {exc.__class__.__name__})"


async def recover_interrupted_jobs(queue: JobQueue) -> int:
    """Re-dispatch jobs left queued/running by a crashed process. Tasks are idempotent, so this is safe."""
    async with get_sessionmaker()() as db:
        rows = (await db.scalars(select(Job).where(Job.status.in_(["queued", "running"])))).all()
        ids = [j.id for j in rows]
        for j in rows:
            j.status = "queued"
        await db.commit()
    for job_id in ids:
        await queue._dispatch(job_id)
    if ids:
        logger.info("recovered interrupted jobs", extra={"count": len(ids)})
    return len(ids)


_queue: JobQueue | None = None


def get_queue() -> JobQueue:
    global _queue
    if _queue is None:
        _queue = InlineQueue()
    return _queue


def set_queue(q: JobQueue) -> None:
    global _queue
    _queue = q


async def init_queue() -> JobQueue:
    settings = get_settings()
    global _queue
    if _queue is not None:
        await _queue.start()
        return _queue
    if settings.job_backend == "arq" and settings.redis_url:
        try:
            q: JobQueue = ArqQueue(settings.redis_url)
            await q.start()
            _queue = q
            await _init_redis_rate_limiter(settings.redis_url)
            logger.info("Using ARQ job queue")
            return q
        except Exception:  # noqa: BLE001
            logger.exception("Redis unavailable; falling back to inline job queue")
    _queue = InlineQueue()
    await _queue.start()
    return _queue


async def _init_redis_rate_limiter(url: str) -> None:
    try:
        from redis.asyncio import from_url

        from app.core.rate_limit import RedisLimiter, set_limiter

        r = from_url(url)
        await r.ping()
        set_limiter(RedisLimiter(r))
    except Exception:  # noqa: BLE001
        logger.warning("Redis rate limiter unavailable; using in-memory limiter")


async def shutdown_queue() -> None:
    global _queue
    if _queue is not None:
        await _queue.stop()
    _queue = None


async def queue_status() -> str:
    return await get_queue().status()
