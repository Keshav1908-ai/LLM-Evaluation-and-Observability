"""Alert delivery channels. In-app is always on; webhook and email implement the same interface."""

from __future__ import annotations

import abc
import logging
from typing import Any

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.permissions import ORG_ADMIN_ROLES
from app.models import AlertEvent, AlertRule, Notification, OrganizationMember, Project, ProjectMember

logger = logging.getLogger("llminsight.alerts")


class AlertChannel(abc.ABC):
    name = "base"

    @abc.abstractmethod
    async def deliver(self, db: AsyncSession, project: Project, rule: AlertRule, event: AlertEvent) -> dict[str, Any]: ...


async def project_recipients(db: AsyncSession, project: Project) -> set[Any]:
    members = set((await db.scalars(select(ProjectMember.user_id).where(ProjectMember.project_id == project.id))).all())
    admins = set(
        (
            await db.scalars(
                select(OrganizationMember.user_id).where(
                    OrganizationMember.organization_id == project.organization_id, OrganizationMember.role.in_(list(ORG_ADMIN_ROLES))
                )
            )
        ).all()
    )
    return members | admins


class InAppChannel(AlertChannel):
    name = "in_app"

    async def deliver(self, db: AsyncSession, project: Project, rule: AlertRule, event: AlertEvent) -> dict[str, Any]:
        users = await project_recipients(db, project)
        for uid in users:
            db.add(
                Notification(
                    user_id=uid, project_id=project.id, kind="alert", severity=event.severity,
                    title=f"[{event.severity.upper()}] {rule.name}", body=event.message, link=f"/alerts?event={event.id}",
                )
            )
        return {"channel": self.name, "recipients": len(users)}


class WebhookChannel(AlertChannel):
    name = "webhook"

    def __init__(self, url: str, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.url = url
        self.transport = transport

    async def deliver(self, db: AsyncSession, project: Project, rule: AlertRule, event: AlertEvent) -> dict[str, Any]:
        payload = {
            "type": "llminsight.alert", "project": {"id": str(project.id), "name": project.name},
            "rule": {"id": str(rule.id), "name": rule.name, "metric": rule.metric, "operator": rule.operator, "threshold": rule.threshold},
            "event": {"id": str(event.id), "severity": event.severity, "observed_value": event.observed_value,
                      "message": event.message, "triggered_at": event.triggered_at.isoformat()},
        }
        try:
            async with httpx.AsyncClient(timeout=5, transport=self.transport) as client:
                resp = await client.post(self.url, json=payload)
            return {"channel": self.name, "status_code": resp.status_code}
        except httpx.HTTPError as exc:
            logger.warning("webhook delivery failed", extra={"error": exc.__class__.__name__})
            return {"channel": self.name, "error": exc.__class__.__name__}


class EmailChannel(AlertChannel):
    """Extension point. No SMTP transport ships with the MVP; deliveries are recorded as skipped."""

    name = "email"

    def __init__(self, recipients: list[str]) -> None:
        self.recipients = recipients

    async def deliver(self, db: AsyncSession, project: Project, rule: AlertRule, event: AlertEvent) -> dict[str, Any]:
        return {"channel": self.name, "skipped": "no SMTP transport configured", "recipients": len(self.recipients)}


def channels_for(project: Project, rule: AlertRule) -> list[AlertChannel]:
    settings = (project.settings or {}).get("notifications") or {}
    selected = (rule.configuration or {}).get("channels") or ["in_app"]
    out: list[AlertChannel] = []
    if "in_app" in selected and settings.get("in_app", True):
        out.append(InAppChannel())
    if "webhook" in selected and settings.get("webhook_url"):
        out.append(WebhookChannel(settings["webhook_url"]))
    if "email" in selected and settings.get("email_recipients"):
        out.append(EmailChannel(settings["email_recipients"]))
    return out
