from __future__ import annotations

import uuid

from fastapi import APIRouter, Response
from sqlalchemy import select

from app.core.audit import audit_from_ctx
from app.core.config import get_settings as get_app_settings
from app.core.deps import CurrentPrincipal, CurrentUser, DbSession, ProjectContext, resolve_project_context
from app.core.errors import ConflictError, NotFoundError, ValidationAppError
from app.core.permissions import Permission
from app.core.redaction import validate_policy
from app.models import ApiKey, Environment, Organization
from app.modules.projects.schemas import (
    ApiKeyCreate,
    ApiKeyCreated,
    ApiKeyOut,
    ApiKeyRotate,
    ApiKeyRotated,
    EnvironmentCreate,
    EnvironmentOut,
    ProjectCreate,
    ProjectMemberAdd,
    ProjectMemberOut,
    ProjectMemberUpdate,
    ProjectOut,
    ProjectSettings,
    ProjectUpdate,
    RetentionRunOut,
)
from app.modules.projects.service import ProjectService

router = APIRouter(prefix="/projects", tags=["projects"])


async def _ctx(db: DbSession, principal: CurrentPrincipal, project_id: uuid.UUID, perm: Permission) -> ProjectContext:
    ctx = await resolve_project_context(db, principal, project_id)
    ctx.require(perm)
    return ctx


async def _out(db: DbSession, ctx: ProjectContext) -> ProjectOut:
    org = await db.get(Organization, ctx.project.organization_id)
    p = ctx.project
    return ProjectOut(
        id=p.id, organization_id=p.organization_id, organization_name=org.name if org else "", name=p.name, slug=p.slug,
        description=p.description, is_demo=p.is_demo, role=ctx.role, permissions=sorted(x.value for x in ctx.permissions),
        created_at=p.created_at,
    )


@router.get("", response_model=list[ProjectOut])
async def list_projects(user: CurrentUser, db: DbSession, organization_id: uuid.UUID | None = None) -> list[ProjectOut]:
    rows = await ProjectService(db).accessible(user, organization_id)
    return [
        ProjectOut(
            id=p.id, organization_id=p.organization_id, organization_name=o.name, name=p.name, slug=p.slug,
            description=p.description, is_demo=p.is_demo, role=role, permissions=sorted(perms), created_at=p.created_at,
        )
        for p, o, role, perms in rows
    ]


@router.post("", response_model=ProjectOut, status_code=201)
async def create_project(body: ProjectCreate, principal: CurrentPrincipal, user: CurrentUser, db: DbSession) -> ProjectOut:
    project = await ProjectService(db).create(body.organization_id, user, body.name, body.description)
    ctx = await resolve_project_context(db, principal, project.id)
    return await _out(db, ctx)


@router.get("/{project_id}", response_model=ProjectOut)
async def get_project(project_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession) -> ProjectOut:
    ctx = await _ctx(db, principal, project_id, Permission.PROJECT_READ)
    return await _out(db, ctx)


@router.patch("/{project_id}", response_model=ProjectOut)
async def update_project(project_id: uuid.UUID, body: ProjectUpdate, principal: CurrentPrincipal, db: DbSession) -> ProjectOut:
    ctx = await _ctx(db, principal, project_id, Permission.PROJECT_MANAGE)
    if body.name is not None:
        ctx.project.name = body.name.strip()
    if body.description is not None:
        ctx.project.description = body.description
    audit_from_ctx(db, ctx, "project.update", "project", ctx.project_id, **body.model_dump(exclude_none=True))
    await db.commit()
    return await _out(db, ctx)


@router.delete("/{project_id}", status_code=204)
async def delete_project(project_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession) -> Response:
    ctx = await _ctx(db, principal, project_id, Permission.PROJECT_MANAGE)
    from app.core.audit import record_audit

    record_audit(db, action="project.delete", resource_type="project", resource_id=project_id, actor_id=principal.user_id, organization_id=ctx.organization_id, metadata={"name": ctx.project.name})
    await db.delete(ctx.project)
    await db.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------- members


@router.get("/{project_id}/members", response_model=list[ProjectMemberOut])
async def list_project_members(project_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession) -> list[ProjectMemberOut]:
    ctx = await _ctx(db, principal, project_id, Permission.PROJECT_READ)
    return [ProjectMemberOut(**m) for m in await ProjectService(db).members(ctx.project)]


@router.post("/{project_id}/members", status_code=204)
async def add_project_member(project_id: uuid.UUID, body: ProjectMemberAdd, principal: CurrentPrincipal, db: DbSession) -> Response:
    ctx = await _ctx(db, principal, project_id, Permission.MEMBERS_MANAGE)
    await ProjectService(db).add_member(ctx.project, principal.user_id, body.email, body.role)
    return Response(status_code=204)


@router.patch("/{project_id}/members/{user_id}", status_code=204)
async def update_project_member(project_id: uuid.UUID, user_id: uuid.UUID, body: ProjectMemberUpdate, principal: CurrentPrincipal, db: DbSession) -> Response:
    ctx = await _ctx(db, principal, project_id, Permission.MEMBERS_MANAGE)
    await ProjectService(db).update_member(ctx.project, principal.user_id, user_id, body.role)
    return Response(status_code=204)


@router.delete("/{project_id}/members/{user_id}", status_code=204)
async def remove_project_member(project_id: uuid.UUID, user_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession) -> Response:
    ctx = await _ctx(db, principal, project_id, Permission.MEMBERS_MANAGE)
    await ProjectService(db).update_member(ctx.project, principal.user_id, user_id, None)
    return Response(status_code=204)


# ---------------------------------------------------------------- environments


@router.get("/{project_id}/environments", response_model=list[EnvironmentOut])
async def list_environments(project_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession) -> list[EnvironmentOut]:
    await _ctx(db, principal, project_id, Permission.PROJECT_READ)
    rows = await db.scalars(select(Environment).where(Environment.project_id == project_id).order_by(Environment.created_at))
    return [EnvironmentOut.model_validate(e) for e in rows]


@router.post("/{project_id}/environments", response_model=EnvironmentOut, status_code=201)
async def create_environment(project_id: uuid.UUID, body: EnvironmentCreate, principal: CurrentPrincipal, db: DbSession) -> EnvironmentOut:
    ctx = await _ctx(db, principal, project_id, Permission.PROJECT_MANAGE)
    if await db.scalar(select(Environment.id).where(Environment.project_id == project_id, Environment.name == body.name)):
        raise ConflictError("Environment already exists")
    env = Environment(project_id=project_id, name=body.name, color=body.color)
    db.add(env)
    audit_from_ctx(db, ctx, "environment.create", "environment", None, name=body.name)
    await db.commit()
    return EnvironmentOut.model_validate(env)


@router.delete("/{project_id}/environments/{env_id}", status_code=204)
async def delete_environment(project_id: uuid.UUID, env_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession) -> Response:
    ctx = await _ctx(db, principal, project_id, Permission.PROJECT_MANAGE)
    env = await db.get(Environment, env_id)
    if env is None or env.project_id != project_id:
        raise NotFoundError("Environment not found")
    await db.delete(env)
    audit_from_ctx(db, ctx, "environment.delete", "environment", env_id, name=env.name)
    await db.commit()
    return Response(status_code=204)


# ---------------------------------------------------------------- settings


@router.get("/{project_id}/settings", response_model=ProjectSettings)
async def get_settings_(project_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession) -> ProjectSettings:
    ctx = await _ctx(db, principal, project_id, Permission.PROJECT_READ)
    return ProjectSettings.model_validate(ctx.project.settings or {})


@router.put("/{project_id}/settings", response_model=ProjectSettings)
async def put_settings(project_id: uuid.UUID, body: ProjectSettings, principal: CurrentPrincipal, db: DbSession) -> ProjectSettings:
    ctx = await _ctx(db, principal, project_id, Permission.PROJECT_MANAGE)
    errors = validate_policy(body.redaction.model_dump())
    if errors:
        raise ValidationAppError("Invalid redaction policy: " + "; ".join(errors), details=errors)
    ctx.project.settings = body.model_dump(mode="json")
    audit_from_ctx(db, ctx, "project.settings_update", "project", project_id)
    await db.commit()
    return body


@router.post("/{project_id}/retention/run", response_model=RetentionRunOut)
async def run_retention(project_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession) -> RetentionRunOut:
    ctx = await _ctx(db, principal, project_id, Permission.PROJECT_MANAGE)
    svc = ProjectService(db)
    deleted, cutoff = await svc.apply_retention(ctx.project)
    deleted_runs = await svc.apply_evaluation_retention(ctx.project)
    audit_from_ctx(db, ctx, "project.retention_run", "project", project_id, deleted=deleted, deleted_evaluation_runs=deleted_runs)
    await db.commit()
    return RetentionRunOut(deleted_traces=deleted, cutoff=cutoff, details={"deleted_evaluation_runs": deleted_runs})


# ---------------------------------------------------------------- api keys


@router.get("/{project_id}/api-keys", response_model=list[ApiKeyOut])
async def list_api_keys(project_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession) -> list[ApiKeyOut]:
    await _ctx(db, principal, project_id, Permission.API_KEYS_MANAGE)
    rows = await db.scalars(select(ApiKey).where(ApiKey.project_id == project_id).order_by(ApiKey.created_at.desc()))
    return [ApiKeyOut.model_validate(k) for k in rows]


@router.post("/{project_id}/api-keys", response_model=ApiKeyCreated, status_code=201)
async def create_api_key(project_id: uuid.UUID, body: ApiKeyCreate, principal: CurrentPrincipal, db: DbSession) -> ApiKeyCreated:
    ctx = await _ctx(db, principal, project_id, Permission.API_KEYS_MANAGE)
    key, full = await ProjectService(db).create_api_key(ctx.project, principal.user_id, body.name, list(body.scopes), body.expires_in_days)
    return ApiKeyCreated(**ApiKeyOut.model_validate(key).model_dump(), key=full)


@router.delete("/{project_id}/api-keys/{key_id}", response_model=ApiKeyOut)
async def revoke_api_key(project_id: uuid.UUID, key_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession) -> ApiKeyOut:
    ctx = await _ctx(db, principal, project_id, Permission.API_KEYS_MANAGE)
    return ApiKeyOut.model_validate(await ProjectService(db).revoke_api_key(ctx.project, principal.user_id, key_id))


@router.post("/{project_id}/api-keys/{key_id}/rotate", response_model=ApiKeyRotated, status_code=201)
async def rotate_api_key(
    project_id: uuid.UUID, key_id: uuid.UUID, principal: CurrentPrincipal, db: DbSession, body: ApiKeyRotate | None = None
) -> ApiKeyRotated:
    ctx = await _ctx(db, principal, project_id, Permission.API_KEYS_MANAGE)
    grace = body.grace_hours if body and body.grace_hours is not None else get_app_settings().api_key_rotation_grace_hours_default
    new, full, old = await ProjectService(db).rotate_api_key(ctx.project, principal.user_id, key_id, grace)
    return ApiKeyRotated(**ApiKeyOut.model_validate(new).model_dump(), key=full, replaced=ApiKeyOut.model_validate(old))
