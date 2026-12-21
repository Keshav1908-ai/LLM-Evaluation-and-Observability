from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field

OrgRoleLiteral = Literal["owner", "admin", "member"]
ProjectRoleLiteral = Literal["owner", "developer", "viewer"]


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=2, max_length=120)
    project_name: str | None = Field(default=None, min_length=2, max_length=120)


class OrganizationUpdate(BaseModel):
    name: str = Field(min_length=2, max_length=120)


class OrganizationOut(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    role: str
    project_count: int
    member_count: int
    created_at: datetime


class MemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    full_name: str
    role: str
    joined_at: datetime


class InviteRequest(BaseModel):
    email: EmailStr
    role: OrgRoleLiteral = "member"
    project_id: uuid.UUID | None = None
    project_role: ProjectRoleLiteral | None = None


class InviteOut(BaseModel):
    status: Literal["added", "invited"]
    email: str
    role: str


class InvitationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    role: str
    project_id: uuid.UUID | None
    project_role: str | None
    created_at: datetime


class RoleUpdate(BaseModel):
    role: OrgRoleLiteral


class AuditLogOut(BaseModel):
    id: uuid.UUID
    action: str
    resource_type: str
    resource_id: str | None
    actor_email: str | None
    actor_type: str
    project_id: uuid.UUID | None
    metadata: dict[str, Any]
    created_at: datetime
