"""Audit logging helper. Entries are added to the caller's session and committed with its transaction."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.models import AuditLog


def record_audit(
    db: AsyncSession,
    *,
    action: str,
    resource_type: str,
    resource_id: uuid.UUID | str | None = None,
    actor_id: uuid.UUID | None = None,
    actor_type: str = "user",
    organization_id: uuid.UUID | None = None,
    project_id: uuid.UUID | None = None,
    metadata: dict[str, Any] | None = None,
    ip_address: str | None = None,
) -> None:
    db.add(
        AuditLog(
            organization_id=organization_id,
            project_id=project_id,
            actor_id=actor_id,
            actor_type=actor_type,
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id) if resource_id else None,
            metadata_=metadata or {},
            ip_address=ip_address,
        )
    )


def audit_from_ctx(db: AsyncSession, ctx: Any, action: str, resource_type: str, resource_id: Any = None, **meta: Any) -> None:
    """Convenience wrapper taking a ProjectContext."""
    principal = ctx.principal
    record_audit(
        db,
        action=action,
        resource_type=resource_type,
        resource_id=resource_id,
        actor_id=principal.user_id,
        actor_type=principal.kind,
        organization_id=ctx.organization_id,
        project_id=ctx.project_id,
        metadata=meta or None,
    )
