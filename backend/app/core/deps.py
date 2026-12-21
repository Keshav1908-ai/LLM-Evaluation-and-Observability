"""Authentication and project-authorization dependencies."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Annotated

from fastapi import Depends, Header, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import get_db, utcnow
from app.core.errors import AuthenticationError, NotFoundError, PermissionDeniedError
from app.core.permissions import API_KEY_SCOPE_PERMISSIONS, Permission, effective_permissions, effective_role
from app.core.security import API_KEY_PREFIX, constant_time_equals, hash_token
from app.models import ApiKey, OrganizationMember, Project, ProjectMember, User, UserSession

DbSession = Annotated[AsyncSession, Depends(get_db)]

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


@dataclass
class Principal:
    """The authenticated caller: either a user (cookie session) or a project API key."""

    kind: str  # "user" | "api_key"
    user: User | None = None
    session: UserSession | None = None
    api_key: ApiKey | None = None

    @property
    def user_id(self) -> uuid.UUID | None:
        return self.user.id if self.user else None

    @property
    def actor_label(self) -> str:
        if self.user:
            return self.user.email
        return f"api_key:{self.api_key.prefix}" if self.api_key else "anonymous"


@dataclass
class ProjectContext:
    principal: Principal
    project: Project
    role: str | None
    permissions: set[Permission] = field(default_factory=set)

    @property
    def project_id(self) -> uuid.UUID:
        return self.project.id

    @property
    def organization_id(self) -> uuid.UUID:
        return self.project.organization_id

    def require(self, permission: Permission) -> None:
        if permission not in self.permissions:
            raise PermissionDeniedError(f"Missing permission '{permission.value}' for this project")


async def _principal_from_api_key(db: AsyncSession, raw: str) -> Principal:
    key = await db.scalar(select(ApiKey).where(ApiKey.key_hash == hash_token(raw)))
    now = utcnow()
    if key is None or key.revoked_at is not None or (key.expires_at and key.expires_at < now):
        raise AuthenticationError("Invalid or revoked API key")
    # Throttle last_used_at writes to once per minute.
    if key.last_used_at is None or now - key.last_used_at > timedelta(minutes=1):
        key.last_used_at = now
        await db.commit()
    return Principal(kind="api_key", api_key=key)


async def _principal_from_session(db: AsyncSession, request: Request, token: str) -> Principal:
    session = await db.scalar(select(UserSession).where(UserSession.token_hash == hash_token(token)))
    now = utcnow()
    if session is None or session.revoked_at is not None or session.expires_at < now:
        raise AuthenticationError("Session expired; please sign in again")
    user = await db.get(User, session.user_id)
    if user is None or not user.is_active:
        raise AuthenticationError("Account disabled")
    if request.method not in SAFE_METHODS:
        header = request.headers.get("x-csrf-token", "")
        if not header or not constant_time_equals(header, session.csrf_token):
            raise PermissionDeniedError("CSRF token missing or invalid", code="csrf_failed")
    if now - session.last_seen_at > timedelta(minutes=5):
        session.last_seen_at = now
        await db.commit()
    return Principal(kind="user", user=user, session=session)


async def get_principal(request: Request, db: DbSession) -> Principal:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        raw = auth[7:].strip()
        if raw.startswith(API_KEY_PREFIX):
            return await _principal_from_api_key(db, raw)
        raise AuthenticationError("Unsupported bearer token")
    token = request.cookies.get(get_settings().session_cookie_name)
    if not token:
        raise AuthenticationError("Not authenticated")
    return await _principal_from_session(db, request, token)


CurrentPrincipal = Annotated[Principal, Depends(get_principal)]


async def get_current_user(principal: CurrentPrincipal) -> User:
    if principal.user is None:
        raise PermissionDeniedError("This endpoint requires a user session, not an API key")
    return principal.user


CurrentUser = Annotated[User, Depends(get_current_user)]


async def resolve_project_context(db: AsyncSession, principal: Principal, project_id: uuid.UUID) -> ProjectContext:
    project = await db.get(Project, project_id)
    # Do not distinguish "does not exist" from "not yours": both are 404 to avoid tenant enumeration.
    if project is None:
        raise NotFoundError("Project not found")

    if principal.kind == "api_key":
        assert principal.api_key is not None
        if principal.api_key.project_id != project.id:
            raise NotFoundError("Project not found")
        perms: set[Permission] = set()
        for scope in principal.api_key.scopes or []:
            perms |= API_KEY_SCOPE_PERMISSIONS.get(scope, set())
        return ProjectContext(principal=principal, project=project, role="api_key", permissions=perms)

    assert principal.user is not None
    org_member = await db.scalar(
        select(OrganizationMember).where(
            OrganizationMember.organization_id == project.organization_id,
            OrganizationMember.user_id == principal.user.id,
        )
    )
    if org_member is None:
        raise NotFoundError("Project not found")
    proj_member = await db.scalar(
        select(ProjectMember).where(ProjectMember.project_id == project.id, ProjectMember.user_id == principal.user.id)
    )
    org_role = org_member.role
    project_role = proj_member.role if proj_member else None
    perms = effective_permissions(org_role, project_role)
    if not perms:
        raise NotFoundError("Project not found")
    return ProjectContext(
        principal=principal, project=project, role=effective_role(org_role, project_role), permissions=perms
    )


def _parse_project_id(value: str | None) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(value)
    except ValueError as exc:
        raise NotFoundError("Project not found") from exc


async def get_project_context(
    request: Request,
    principal: CurrentPrincipal,
    db: DbSession,
    x_project_id: Annotated[str | None, Header(alias="X-Project-ID")] = None,
) -> ProjectContext:
    project_id = _parse_project_id(x_project_id)
    if project_id is None:
        if principal.kind == "api_key" and principal.api_key is not None:
            project_id = principal.api_key.project_id
        else:
            raise NotFoundError("No project selected (send the X-Project-ID header)", code="project_required")
    ctx = await resolve_project_context(db, principal, project_id)
    # Reads always need project:read (an ingest-only API key cannot list data).
    # Mutating endpoints declare their own permission via `require(...)` / `ctx.require(...)`.
    if request.method in SAFE_METHODS:
        ctx.require(Permission.PROJECT_READ)
    return ctx


ProjectCtx = Annotated[ProjectContext, Depends(get_project_context)]


def require(permission: Permission):  # noqa: ANN201 - returns a FastAPI dependency
    """Dependency factory: `ctx: ProjectContext = Depends(require(Permission.X))`."""

    async def _dep(ctx: ProjectCtx) -> ProjectContext:
        ctx.require(permission)
        return ctx

    return _dep


def client_ip(request: Request) -> str | None:
    return request.client.host if request.client else None
