from __future__ import annotations

import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.database import utcnow
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError
from app.core.permissions import ORG_ADMIN_ROLES, effective_permissions, effective_role
from app.core.security import generate_api_key
from app.core.utils import slugify, unique_suffix
from app.models import (
    ApiKey,
    AuditLog,
    Environment,
    EvaluationResult,
    EvaluationRun,
    Experiment,
    Notification,
    Organization,
    OrganizationMember,
    Project,
    ProjectMember,
    ProjectRole,
    ProviderConnection,
    Trace,
    User,
)
from app.modules.projects.schemas import ProjectSettings

DEFAULT_ENVIRONMENTS = [("production", "emerald"), ("staging", "amber"), ("development", "sky")]


class ProjectService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def create(self, org_id: uuid.UUID, user: User, name: str, description: str, *, commit: bool = True, is_demo: bool = False) -> Project:
        member = await self.db.scalar(
            select(OrganizationMember).where(OrganizationMember.organization_id == org_id, OrganizationMember.user_id == user.id)
        )
        if member is None:
            raise NotFoundError("Organization not found")
        if member.role not in ORG_ADMIN_ROLES:
            raise PermissionDeniedError("Only organization owners and admins can create projects")
        base = slugify(name)
        slug = base
        while await self.db.scalar(select(Project.id).where(Project.organization_id == org_id, Project.slug == slug)):
            slug = f"{base}-{unique_suffix()}"
        project = Project(
            organization_id=org_id, name=name.strip(), slug=slug, description=description,
            settings=ProjectSettings().model_dump(mode="json"), is_demo=is_demo,
        )
        self.db.add(project)
        await self.db.flush()
        self.db.add(ProjectMember(project_id=project.id, user_id=user.id, role=ProjectRole.OWNER))
        for env, color in DEFAULT_ENVIRONMENTS:
            self.db.add(Environment(project_id=project.id, name=env, color=color))
        # Every project starts with an offline mock provider so it is usable without API keys.
        self.db.add(
            ProviderConnection(
                project_id=project.id, name="Mock (offline)", provider="mock", default_model="mock-medium",
                status="healthy", configuration={"latency_scale": 0.0}, created_by=user.id,
            )
        )
        record_audit(self.db, action="project.create", resource_type="project", resource_id=project.id, actor_id=user.id, organization_id=org_id, project_id=project.id)
        if commit:
            await self.db.commit()
        return project

    async def accessible(self, user: User, org_id: uuid.UUID | None = None) -> list[tuple[Project, Organization, str | None, set[str]]]:
        q = (
            select(Project, Organization, OrganizationMember.role, ProjectMember.role)
            .join(Organization, Organization.id == Project.organization_id)
            .join(
                OrganizationMember,
                (OrganizationMember.organization_id == Project.organization_id) & (OrganizationMember.user_id == user.id),
            )
            .outerjoin(ProjectMember, (ProjectMember.project_id == Project.id) & (ProjectMember.user_id == user.id))
            .order_by(Organization.name, Project.name)
        )
        if org_id:
            q = q.where(Project.organization_id == org_id)
        out = []
        for project, org, org_role, proj_role in (await self.db.execute(q)).all():
            perms = effective_permissions(org_role, proj_role)
            if perms:
                out.append((project, org, effective_role(org_role, proj_role), {p.value for p in perms}))
        return out

    async def members(self, project: Project) -> list[dict[str, Any]]:
        explicit = (
            await self.db.execute(
                select(ProjectMember, User).join(User, User.id == ProjectMember.user_id).where(ProjectMember.project_id == project.id)
            )
        ).all()
        seen = {u.id for _, u in explicit}
        out = [{"user_id": u.id, "email": u.email, "full_name": u.full_name, "role": m.role, "source": "project"} for m, u in explicit]
        admins = (
            await self.db.execute(
                select(OrganizationMember, User)
                .join(User, User.id == OrganizationMember.user_id)
                .where(OrganizationMember.organization_id == project.organization_id, OrganizationMember.role.in_(list(ORG_ADMIN_ROLES)))
            )
        ).all()
        for _member, u in admins:
            if u.id not in seen:
                out.append({"user_id": u.id, "email": u.email, "full_name": u.full_name, "role": "owner", "source": "organization"})
        return out

    async def add_member(self, project: Project, actor_id: uuid.UUID | None, email: str, role: str) -> None:
        user = await self.db.scalar(select(User).where(User.email == email.lower().strip()))
        if user is None:
            raise NotFoundError("No user with that email. Invite them to the organization first.")
        org_member = await self.db.scalar(
            select(OrganizationMember.id).where(
                OrganizationMember.organization_id == project.organization_id, OrganizationMember.user_id == user.id
            )
        )
        if org_member is None:
            raise PermissionDeniedError("User must be a member of the organization")
        if await self.db.scalar(select(ProjectMember.id).where(ProjectMember.project_id == project.id, ProjectMember.user_id == user.id)):
            raise ConflictError("User is already a project member")
        self.db.add(ProjectMember(project_id=project.id, user_id=user.id, role=role))
        record_audit(self.db, action="project_member.add", resource_type="project_member", resource_id=user.id, actor_id=actor_id, organization_id=project.organization_id, project_id=project.id, metadata={"role": role})
        await self.db.commit()

    async def update_member(self, project: Project, actor_id: uuid.UUID | None, user_id: uuid.UUID, role: str | None) -> None:
        pm = await self.db.scalar(select(ProjectMember).where(ProjectMember.project_id == project.id, ProjectMember.user_id == user_id))
        if pm is None:
            raise NotFoundError("Project member not found")
        if role is None:
            await self.db.delete(pm)
            action = "project_member.remove"
        else:
            pm.role = role
            action = "project_member.role_changed"
        record_audit(self.db, action=action, resource_type="project_member", resource_id=user_id, actor_id=actor_id, organization_id=project.organization_id, project_id=project.id, metadata={"role": role})
        await self.db.commit()

    # ------------------------------------------------------------------ api keys

    async def create_api_key(self, project: Project, actor_id: uuid.UUID | None, name: str, scopes: list[str], expires_in_days: int | None) -> tuple[ApiKey, str]:
        full, prefix, key_hash = generate_api_key()
        key = ApiKey(
            project_id=project.id, name=name, prefix=prefix, key_hash=key_hash, scopes=scopes, created_by=actor_id,
            expires_at=utcnow() + timedelta(days=expires_in_days) if expires_in_days else None,
        )
        self.db.add(key)
        await self.db.flush()
        record_audit(self.db, action="api_key.create", resource_type="api_key", resource_id=key.id, actor_id=actor_id, organization_id=project.organization_id, project_id=project.id, metadata={"name": name, "scopes": scopes, "prefix": prefix})
        await self.db.commit()
        return key, full

    async def revoke_api_key(self, project: Project, actor_id: uuid.UUID | None, key_id: uuid.UUID) -> ApiKey:
        key = await self.db.get(ApiKey, key_id)
        if key is None or key.project_id != project.id:
            raise NotFoundError("API key not found")
        if key.revoked_at is None:
            key.revoked_at = utcnow()
            record_audit(self.db, action="api_key.revoke", resource_type="api_key", resource_id=key.id, actor_id=actor_id, organization_id=project.organization_id, project_id=project.id)
            await self.db.commit()
        return key

    async def rotate_api_key(self, project: Project, actor_id: uuid.UUID | None, key_id: uuid.UUID, grace_hours: int) -> tuple[ApiKey, str, ApiKey]:
        """Issue a replacement key with the same name, scopes and lifetime; the old key keeps working for `grace_hours`.

        Returns (new key, new plaintext secret, old key). grace_hours=0 revokes the old key immediately.
        """
        old = await self.db.get(ApiKey, key_id)
        if old is None or old.project_id != project.id:
            raise NotFoundError("API key not found")
        now = utcnow()
        if old.revoked_at is not None or (old.expires_at is not None and old.expires_at <= now):
            raise ConflictError("Only an active key can be rotated", code="api_key_inactive")
        lifetime = (old.expires_at - old.created_at) if old.expires_at is not None else None
        full, prefix, key_hash = generate_api_key()
        new = ApiKey(
            project_id=project.id, name=old.name, prefix=prefix, key_hash=key_hash, scopes=list(old.scopes), created_by=actor_id,
            expires_at=now + lifetime if lifetime is not None else None,
        )
        self.db.add(new)
        if grace_hours <= 0:
            old.revoked_at = now
        else:
            grace_end = now + timedelta(hours=grace_hours)
            # Never extend the old key past its own expiry.
            old.expires_at = min(old.expires_at, grace_end) if old.expires_at is not None else grace_end
        await self.db.flush()
        record_audit(
            self.db, action="api_key.rotate", resource_type="api_key", resource_id=new.id, actor_id=actor_id,
            organization_id=project.organization_id, project_id=project.id,
            metadata={"name": old.name, "old_key_id": str(old.id), "old_prefix": old.prefix, "new_prefix": prefix,
                      "grace_hours": grace_hours, "old_key_valid_until": (old.revoked_at or old.expires_at).isoformat()},
        )
        await self.db.commit()
        return new, full, old

    # ------------------------------------------------------------------ retention

    async def apply_retention(self, project: Project) -> tuple[int, Any]:
        days = int((project.settings or {}).get("retention_days", 30))
        cutoff = utcnow() - timedelta(days=days)
        result = await self.db.execute(delete(Trace).where(Trace.project_id == project.id, Trace.start_time < cutoff))
        await self.db.commit()
        return result.rowcount or 0, cutoff

    async def apply_evaluation_retention(self, project: Project) -> int:
        """Delete finished evaluation runs older than the project's evaluation_retention_days (results cascade).

        Runs still referenced as a baseline (by an experiment or another run) are kept so regression checks keep working.
        """
        days = (project.settings or {}).get("evaluation_retention_days")
        if not days:
            return 0
        cutoff = utcnow() - timedelta(days=int(days))
        baseline_runs = select(EvaluationRun.baseline_run_id).where(EvaluationRun.baseline_run_id.is_not(None))
        baseline_exps = select(Experiment.baseline_run_id).where(Experiment.baseline_run_id.is_not(None))
        ids = (
            await self.db.scalars(
                select(EvaluationRun.id).where(
                    EvaluationRun.project_id == project.id,
                    EvaluationRun.status.in_(["completed", "failed", "cancelled"]),
                    EvaluationRun.created_at < cutoff,
                    EvaluationRun.id.not_in(baseline_runs),
                    EvaluationRun.id.not_in(baseline_exps),
                )
            )
        ).all()
        if not ids:
            return 0
        # Results first: bulk deletes do not rely on the database honouring ON DELETE CASCADE.
        await self.db.execute(delete(EvaluationResult).where(EvaluationResult.evaluation_run_id.in_(ids)))
        await self.db.execute(delete(EvaluationRun).where(EvaluationRun.id.in_(ids)))
        await self.db.commit()
        return len(ids)


async def apply_global_retention(db: AsyncSession, notification_days: int, audit_days: int) -> dict[str, int]:
    """Delete notifications and audit log entries older than the platform-wide windows (0 = keep forever)."""
    out = {"deleted_notifications": 0, "deleted_audit_logs": 0}
    now = utcnow()
    if notification_days > 0:
        r = await db.execute(delete(Notification).where(Notification.created_at < now - timedelta(days=notification_days)))
        out["deleted_notifications"] = r.rowcount or 0
    if audit_days > 0:
        r = await db.execute(delete(AuditLog).where(AuditLog.created_at < now - timedelta(days=audit_days)))
        out["deleted_audit_logs"] = r.rowcount or 0
    await db.commit()
    return out
