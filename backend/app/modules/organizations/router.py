from __future__ import annotations

import uuid

from fastapi import APIRouter, Query, Response
from sqlalchemy import func, select

from app.core.deps import CurrentUser, DbSession
from app.core.mailer import invitation_mail, send_in_background
from app.core.pagination import Page
from app.models import AuditLog, Organization, OrganizationInvitation, User
from app.modules.organizations.schemas import (
    AuditLogOut,
    InvitationOut,
    InviteOut,
    InviteRequest,
    MemberOut,
    OrganizationCreate,
    OrganizationOut,
    OrganizationUpdate,
    RoleUpdate,
)
from app.modules.organizations.service import OrganizationService
from app.modules.projects.service import ProjectService

router = APIRouter(prefix="/organizations", tags=["organizations"])


@router.get("", response_model=list[OrganizationOut])
async def list_organizations(user: CurrentUser, db: DbSession) -> list[OrganizationOut]:
    rows = await OrganizationService(db).list_for_user(user)
    return [
        OrganizationOut(id=o.id, name=o.name, slug=o.slug, role=role, project_count=pc, member_count=mc, created_at=o.created_at)
        for o, role, pc, mc in rows
    ]


@router.post("", response_model=OrganizationOut, status_code=201)
async def create_organization(body: OrganizationCreate, user: CurrentUser, db: DbSession) -> OrganizationOut:
    svc = OrganizationService(db)
    org = await svc.create(user, body.name)
    project_count = 0
    if body.project_name:
        await ProjectService(db).create(org.id, user, body.project_name, "", commit=False)
        project_count = 1
    await db.commit()
    return OrganizationOut(id=org.id, name=org.name, slug=org.slug, role="owner", project_count=project_count, member_count=1, created_at=org.created_at)


@router.patch("/{org_id}", response_model=OrganizationOut)
async def update_organization(org_id: uuid.UUID, body: OrganizationUpdate, user: CurrentUser, db: DbSession) -> OrganizationOut:
    svc = OrganizationService(db)
    member = await svc.require_admin(org_id, user)
    org = await db.get(Organization, org_id)
    assert org is not None
    org.name = body.name.strip()
    await db.commit()
    rows = {o.id: (pc, mc) for o, _, pc, mc in await svc.list_for_user(user)}
    pc, mc = rows.get(org.id, (0, 0))
    return OrganizationOut(id=org.id, name=org.name, slug=org.slug, role=member.role, project_count=pc, member_count=mc, created_at=org.created_at)


@router.get("/{org_id}/members", response_model=list[MemberOut])
async def list_members(org_id: uuid.UUID, user: CurrentUser, db: DbSession) -> list[MemberOut]:
    svc = OrganizationService(db)
    await svc.membership(org_id, user)
    return [
        MemberOut(user_id=u.id, email=u.email, full_name=u.full_name, role=m.role, joined_at=m.joined_at)
        for m, u in await svc.members(org_id)
    ]


@router.post("/{org_id}/members", response_model=InviteOut, status_code=201)
async def invite_member(org_id: uuid.UUID, body: InviteRequest, user: CurrentUser, db: DbSession) -> InviteOut:
    status = await OrganizationService(db).invite(org_id, user, body.email, body.role, body.project_id, body.project_role)
    org = await db.get(Organization, org_id)
    send_in_background(
        invitation_mail(
            body.email.lower().strip(), org.name if org else "your organization", user.full_name or user.email, body.role,
            existing_user=status == "added",
        )
    )
    return InviteOut(status=status, email=body.email, role=body.role)  # type: ignore[arg-type]


@router.patch("/{org_id}/members/{user_id}", status_code=204)
async def update_member_role(org_id: uuid.UUID, user_id: uuid.UUID, body: RoleUpdate, user: CurrentUser, db: DbSession) -> Response:
    await OrganizationService(db).update_role(org_id, user, user_id, body.role)
    return Response(status_code=204)


@router.delete("/{org_id}/members/{user_id}", status_code=204)
async def remove_member(org_id: uuid.UUID, user_id: uuid.UUID, user: CurrentUser, db: DbSession) -> Response:
    await OrganizationService(db).remove_member(org_id, user, user_id)
    return Response(status_code=204)


@router.get("/{org_id}/invitations", response_model=list[InvitationOut])
async def list_invitations(org_id: uuid.UUID, user: CurrentUser, db: DbSession) -> list[InvitationOut]:
    await OrganizationService(db).require_admin(org_id, user)
    rows = await db.scalars(
        select(OrganizationInvitation)
        .where(OrganizationInvitation.organization_id == org_id, OrganizationInvitation.accepted_at.is_(None))
        .order_by(OrganizationInvitation.created_at.desc())
    )
    return [InvitationOut.model_validate(r) for r in rows]


@router.delete("/{org_id}/invitations/{invitation_id}", status_code=204)
async def revoke_invitation(org_id: uuid.UUID, invitation_id: uuid.UUID, user: CurrentUser, db: DbSession) -> Response:
    await OrganizationService(db).require_admin(org_id, user)
    inv = await db.get(OrganizationInvitation, invitation_id)
    if inv is not None and inv.organization_id == org_id:
        await db.delete(inv)
        await db.commit()
    return Response(status_code=204)


@router.get("/{org_id}/audit-logs", response_model=Page[AuditLogOut])
async def audit_logs(
    org_id: uuid.UUID,
    user: CurrentUser,
    db: DbSession,
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    action: str | None = None,
) -> Page[AuditLogOut]:
    await OrganizationService(db).require_admin(org_id, user)
    q = select(AuditLog, User.email).outerjoin(User, User.id == AuditLog.actor_id).where(AuditLog.organization_id == org_id)
    if action:
        q = q.where(AuditLog.action.like(f"{action}%"))
    total = await db.scalar(select(func.count()).select_from(q.subquery())) or 0
    rows = (await db.execute(q.order_by(AuditLog.created_at.desc()).offset((page - 1) * page_size).limit(page_size))).all()
    return Page(
        items=[
            AuditLogOut(
                id=a.id, action=a.action, resource_type=a.resource_type, resource_id=a.resource_id, actor_email=email,
                actor_type=a.actor_type, project_id=a.project_id, metadata=a.metadata_ or {}, created_at=a.created_at,
            )
            for a, email in rows
        ],
        total=total,
        page=page,
        page_size=page_size,
    )
