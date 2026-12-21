from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, Query, Response
from pydantic import BaseModel, ConfigDict
from sqlalchemy import func, select, update

from app.core.database import utcnow
from app.core.deps import CurrentUser, DbSession
from app.models import Notification

router = APIRouter(prefix="/notifications", tags=["notifications"])


class NotificationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID | None
    kind: str
    severity: str
    title: str
    body: str
    link: str | None
    read_at: datetime | None
    created_at: datetime


class NotificationList(BaseModel):
    items: list[NotificationOut]
    unread: int


@router.get("", response_model=NotificationList)
async def list_notifications(user: CurrentUser, db: DbSession, project_id: uuid.UUID | None = None, limit: int = Query(30, ge=1, le=100)) -> NotificationList:
    q = select(Notification).where(Notification.user_id == user.id)
    if project_id:
        q = q.where(Notification.project_id == project_id)
    rows = (await db.scalars(q.order_by(Notification.created_at.desc()).limit(limit))).all()
    unread_q = select(func.count(Notification.id)).where(Notification.user_id == user.id, Notification.read_at.is_(None))
    if project_id:
        unread_q = unread_q.where(Notification.project_id == project_id)
    return NotificationList(items=[NotificationOut.model_validate(n) for n in rows], unread=await db.scalar(unread_q) or 0)


@router.post("/{notification_id}/read", status_code=204)
async def mark_read(notification_id: uuid.UUID, user: CurrentUser, db: DbSession) -> Response:
    await db.execute(update(Notification).where(Notification.id == notification_id, Notification.user_id == user.id).values(read_at=utcnow()))
    await db.commit()
    return Response(status_code=204)


@router.post("/read-all", status_code=204)
async def mark_all_read(user: CurrentUser, db: DbSession) -> Response:
    await db.execute(update(Notification).where(Notification.user_id == user.id, Notification.read_at.is_(None)).values(read_at=utcnow()))
    await db.commit()
    return Response(status_code=204)
