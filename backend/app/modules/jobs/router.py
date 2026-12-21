from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import select

from app.core.deps import DbSession, ProjectCtx
from app.core.errors import NotFoundError
from app.models import Job

router = APIRouter(prefix="/jobs", tags=["jobs"])


class JobOut(BaseModel):
    id: uuid.UUID
    type: str
    status: str
    progress: float
    attempts: int
    max_attempts: int
    result: dict[str, Any] | None
    error: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


def _out(j: Job) -> JobOut:
    return JobOut(id=j.id, type=j.type, status=j.status, progress=float(j.progress or 0), attempts=j.attempts, max_attempts=j.max_attempts,
                  result=j.result, error=j.error, created_at=j.created_at, started_at=j.started_at, finished_at=j.finished_at)


@router.get("", response_model=list[JobOut])
async def list_jobs(ctx: ProjectCtx, db: DbSession, status: str | None = None) -> list[JobOut]:
    q = select(Job).where(Job.project_id == ctx.project_id)
    if status:
        q = q.where(Job.status == status)
    return [_out(j) for j in (await db.scalars(q.order_by(Job.created_at.desc()).limit(50))).all()]


@router.get("/{job_id}", response_model=JobOut)
async def get_job(job_id: uuid.UUID, ctx: ProjectCtx, db: DbSession) -> JobOut:
    job = await db.get(Job, job_id)
    if job is None or job.project_id != ctx.project_id:
        raise NotFoundError("Job not found")
    return _out(job)
