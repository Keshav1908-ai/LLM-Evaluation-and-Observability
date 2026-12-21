from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.audit import record_audit
from app.core.errors import ConflictError, NotFoundError, PermissionDeniedError, ValidationAppError
from app.core.permissions import ORG_ADMIN_ROLES
from app.core.utils import slugify, unique_suffix
from app.models import (
    Organization,
    OrganizationInvitation,
    OrganizationMember,
    OrgRole,
    Project,
    ProjectMember,
    User,
)


class OrganizationService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def membership(self, org_id: uuid.UUID, user: User) -> OrganizationMember:
        member = await self.db.scalar(
            select(OrganizationMember).where(
                OrganizationMember.organization_id == org_id, OrganizationMember.user_id == user.id
            )
        )
        if member is None:
            raise NotFoundError("Organization not found")
        return member

    async def require_admin(self, org_id: uuid.UUID, user: User) -> OrganizationMember:
        member = await self.membership(org_id, user)
        if member.role not in ORG_ADMIN_ROLES:
            raise PermissionDeniedError("Organization administrator role required")
        return member

    async def unique_slug(self, name: str) -> str:
        base = slugify(name, 60)
        slug = base
        while await self.db.scalar(select(Organization.id).where(Organization.slug == slug)):
            slug = f"{base}-{unique_suffix()}"
        return slug

    async def create(self, user: User, name: str) -> Organization:
        org = Organization(name=name.strip(), slug=await self.unique_slug(name))
        self.db.add(org)
        await self.db.flush()
        self.db.add(OrganizationMember(organization_id=org.id, user_id=user.id, role=OrgRole.OWNER))
        await self.db.flush()
        record_audit(self.db, action="organization.create", resource_type="organization", resource_id=org.id, actor_id=user.id, organization_id=org.id)
        return org

    async def list_for_user(self, user: User) -> list[tuple[Organization, str, int, int]]:
        project_counts = (
            select(Project.organization_id, func.count(Project.id).label("n")).group_by(Project.organization_id).subquery()
        )
        member_counts = (
            select(OrganizationMember.organization_id, func.count(OrganizationMember.id).label("n"))
            .group_by(OrganizationMember.organization_id)
            .subquery()
        )
        rows = (
            await self.db.execute(
                select(Organization, OrganizationMember.role, project_counts.c.n, member_counts.c.n)
                .join(OrganizationMember, OrganizationMember.organization_id == Organization.id)
                .outerjoin(project_counts, project_counts.c.organization_id == Organization.id)
                .outerjoin(member_counts, member_counts.c.organization_id == Organization.id)
                .where(OrganizationMember.user_id == user.id)
                .order_by(Organization.created_at)
            )
        ).all()
        return [(o, r, pc or 0, mc or 0) for o, r, pc, mc in rows]

    async def members(self, org_id: uuid.UUID) -> list[tuple[OrganizationMember, User]]:
        return list(
            (
                await self.db.execute(
                    select(OrganizationMember, User)
                    .join(User, User.id == OrganizationMember.user_id)
                    .where(OrganizationMember.organization_id == org_id)
                    .order_by(OrganizationMember.joined_at)
                )
            ).all()
        )

    async def invite(
        self, org_id: uuid.UUID, actor: User, email: str, role: str, project_id: uuid.UUID | None, project_role: str | None
    ) -> str:
        email = email.lower().strip()
        actor_member = await self.require_admin(org_id, actor)
        if role == OrgRole.OWNER and actor_member.role != OrgRole.OWNER:
            raise PermissionDeniedError("Only owners can grant the owner role")
        if project_id is not None:
            project = await self.db.get(Project, project_id)
            if project is None or project.organization_id != org_id:
                raise ValidationAppError("Project does not belong to this organization")
        user = await self.db.scalar(select(User).where(User.email == email))
        if user is not None:
            exists = await self.db.scalar(
                select(OrganizationMember.id).where(
                    OrganizationMember.organization_id == org_id, OrganizationMember.user_id == user.id
                )
            )
            if exists:
                raise ConflictError("User is already a member")
            self.db.add(OrganizationMember(organization_id=org_id, user_id=user.id, role=role))
            if project_id and project_role:
                self.db.add(ProjectMember(project_id=project_id, user_id=user.id, role=project_role))
            status = "added"
        else:
            if await self.db.scalar(
                select(OrganizationInvitation.id).where(
                    OrganizationInvitation.organization_id == org_id, OrganizationInvitation.email == email
                )
            ):
                raise ConflictError("An invitation for this email already exists")
            self.db.add(
                OrganizationInvitation(
                    organization_id=org_id, email=email, role=role, project_id=project_id,
                    project_role=project_role, invited_by=actor.id,
                )
            )
            status = "invited"
        record_audit(self.db, action=f"member.{status}", resource_type="organization_member", actor_id=actor.id, organization_id=org_id, metadata={"email": email, "role": role})
        await self.db.commit()
        return status

    async def update_role(self, org_id: uuid.UUID, actor: User, user_id: uuid.UUID, role: str) -> None:
        actor_member = await self.require_admin(org_id, actor)
        member = await self.db.scalar(
            select(OrganizationMember).where(OrganizationMember.organization_id == org_id, OrganizationMember.user_id == user_id)
        )
        if member is None:
            raise NotFoundError("Member not found")
        if (role == OrgRole.OWNER or member.role == OrgRole.OWNER) and actor_member.role != OrgRole.OWNER:
            raise PermissionDeniedError("Only owners can change owner roles")
        if member.role == OrgRole.OWNER and role != OrgRole.OWNER:
            await self._ensure_other_owner(org_id, user_id)
        member.role = role
        record_audit(self.db, action="member.role_changed", resource_type="organization_member", resource_id=user_id, actor_id=actor.id, organization_id=org_id, metadata={"role": role})
        await self.db.commit()

    async def remove_member(self, org_id: uuid.UUID, actor: User, user_id: uuid.UUID) -> None:
        actor_member = await self.require_admin(org_id, actor)
        member = await self.db.scalar(
            select(OrganizationMember).where(OrganizationMember.organization_id == org_id, OrganizationMember.user_id == user_id)
        )
        if member is None:
            raise NotFoundError("Member not found")
        if member.role == OrgRole.OWNER:
            if actor_member.role != OrgRole.OWNER:
                raise PermissionDeniedError("Only owners can remove owners")
            await self._ensure_other_owner(org_id, user_id)
        project_ids = select(Project.id).where(Project.organization_id == org_id)
        for pm in (
            await self.db.scalars(select(ProjectMember).where(ProjectMember.user_id == user_id, ProjectMember.project_id.in_(project_ids)))
        ).all():
            await self.db.delete(pm)
        await self.db.delete(member)
        record_audit(self.db, action="member.removed", resource_type="organization_member", resource_id=user_id, actor_id=actor.id, organization_id=org_id)
        await self.db.commit()

    async def _ensure_other_owner(self, org_id: uuid.UUID, user_id: uuid.UUID) -> None:
        owners = await self.db.scalar(
            select(func.count(OrganizationMember.id)).where(
                OrganizationMember.organization_id == org_id,
                OrganizationMember.role == OrgRole.OWNER,
                OrganizationMember.user_id != user_id,
            )
        )
        if not owners:
            raise ValidationAppError("An organization must keep at least one owner")
