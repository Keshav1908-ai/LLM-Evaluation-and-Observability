"""Alert delivery channels. In-app is always on; webhook and email implement the same interface."""

from __future__ import annotations

import abc
import asyncio
import ipaddress
import logging
import socket
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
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


class UnsafeDestinationError(Exception):
    pass


async def check_webhook_destination(url: str) -> None:
    """Refuse webhook targets that resolve to private, loopback, link-local or reserved addresses (SSRF guard)."""
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise UnsafeDestinationError("webhook URL must be http(s) with a host")
    if get_settings().webhook_allow_private_networks:
        return
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(parts.hostname, parts.port or (443 if parts.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise UnsafeDestinationError("webhook host does not resolve") from exc
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            raise UnsafeDestinationError("webhook host resolves to a non-public address")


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
            if self.transport is None:  # injected transports are test doubles
                await check_webhook_destination(self.url)
        except UnsafeDestinationError as exc:
            logger.warning("webhook destination refused", extra={"reason": str(exc)})
            return {"channel": self.name, "error": "unsafe_destination", "detail": str(exc)}
        try:
            async with httpx.AsyncClient(timeout=5, transport=self.transport, follow_redirects=False) as client:
                resp = await client.post(self.url, json=payload)
            return {"channel": self.name, "status_code": resp.status_code}
        except httpx.HTTPError as exc:
            logger.warning("webhook delivery failed", extra={"error": exc.__class__.__name__})
            return {"channel": self.name, "error": exc.__class__.__name__}


class EmailChannel(AlertChannel):
    """Sends through the configured mailer (MAIL_BACKEND). With MAIL_BACKEND=disabled deliveries are recorded as skipped."""

    name = "email"

    def __init__(self, recipients: list[str]) -> None:
        self.recipients = recipients

    async def deliver(self, db: AsyncSession, project: Project, rule: AlertRule, event: AlertEvent) -> dict[str, Any]:
        from app.core.mailer import alert_mail, get_mailer

        mail = alert_mail(self.recipients, project.name, rule.name, event.severity, event.message, f"/alerts?event={event.id}")
        try:
            result = await get_mailer().send(mail)
        except Exception as exc:  # noqa: BLE001  (one failing channel must not block the others)
            logger.warning("email alert delivery failed", extra={"error": exc.__class__.__name__})
            return {"channel": self.name, "error": exc.__class__.__name__, "recipients": len(self.recipients)}
        return {"channel": self.name, "recipients": len(self.recipients), **result.as_dict()}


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
