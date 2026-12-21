"""RBAC permission matrix. Single source of truth for authorization decisions."""

from __future__ import annotations

import enum

from app.models.tenancy import OrgRole, ProjectRole


class Permission(enum.StrEnum):
    PROJECT_READ = "project:read"
    PROJECT_MANAGE = "project:manage"
    MEMBERS_MANAGE = "members:manage"
    TRACES_WRITE = "traces:write"
    TRACES_DELETE = "traces:delete"
    PROMPTS_WRITE = "prompts:write"
    PROMPTS_EXECUTE = "prompts:execute"
    DATASETS_WRITE = "datasets:write"
    DATASETS_DELETE = "datasets:delete"
    EVALS_RUN = "evals:run"
    EXPERIMENTS_WRITE = "experiments:write"
    ALERTS_WRITE = "alerts:write"
    ALERTS_ACK = "alerts:ack"
    PROVIDERS_MANAGE = "providers:manage"
    API_KEYS_MANAGE = "api_keys:manage"
    PRICING_MANAGE = "pricing:manage"
    AUDIT_READ = "audit:read"


_VIEWER = {Permission.PROJECT_READ}
_DEVELOPER = _VIEWER | {
    Permission.TRACES_WRITE,
    Permission.PROMPTS_WRITE,
    Permission.PROMPTS_EXECUTE,
    Permission.DATASETS_WRITE,
    Permission.EVALS_RUN,
    Permission.EXPERIMENTS_WRITE,
    Permission.ALERTS_ACK,
}
_OWNER = set(Permission)

PROJECT_ROLE_PERMISSIONS: dict[str, set[Permission]] = {
    ProjectRole.VIEWER: _VIEWER,
    ProjectRole.DEVELOPER: _DEVELOPER,
    ProjectRole.OWNER: _OWNER,
}

# Organization owners/admins act as project owners on every project in their organization.
ORG_ADMIN_ROLES = {OrgRole.OWNER, OrgRole.ADMIN}

# Scopes available to project API keys (machine credentials).
API_KEY_SCOPE_PERMISSIONS: dict[str, set[Permission]] = {
    "ingest": {Permission.TRACES_WRITE},
    "read": {Permission.PROJECT_READ},
    "prompts": {Permission.PROMPTS_EXECUTE, Permission.PROJECT_READ},
}


def effective_permissions(org_role: str | None, project_role: str | None) -> set[Permission]:
    if org_role in ORG_ADMIN_ROLES:
        return set(_OWNER)
    if project_role is None:
        return set()
    return set(PROJECT_ROLE_PERMISSIONS.get(project_role, set()))


def effective_role(org_role: str | None, project_role: str | None) -> str | None:
    if org_role in ORG_ADMIN_ROLES:
        return ProjectRole.OWNER
    return project_role
