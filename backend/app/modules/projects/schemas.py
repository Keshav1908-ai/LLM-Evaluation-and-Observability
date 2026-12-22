from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator

ProjectRoleLiteral = Literal["owner", "developer", "viewer"]


class ProjectCreate(BaseModel):
    organization_id: uuid.UUID
    name: str = Field(min_length=2, max_length=120)
    description: str = Field(default="", max_length=2000)


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=2, max_length=120)
    description: str | None = Field(default=None, max_length=2000)


class ProjectOut(BaseModel):
    id: uuid.UUID
    organization_id: uuid.UUID
    organization_name: str
    name: str
    slug: str
    description: str
    is_demo: bool
    role: str | None
    permissions: list[str]
    created_at: datetime


class ProjectMemberOut(BaseModel):
    user_id: uuid.UUID
    email: str
    full_name: str
    role: str
    source: Literal["project", "organization"]


class ProjectMemberAdd(BaseModel):
    email: EmailStr
    role: ProjectRoleLiteral = "developer"


class ProjectMemberUpdate(BaseModel):
    role: ProjectRoleLiteral


class EnvironmentCreate(BaseModel):
    name: str = Field(min_length=1, max_length=60, pattern=r"^[a-zA-Z0-9_\-]+$")
    color: str = Field(default="violet", max_length=20)


class EnvironmentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    color: str
    created_at: datetime


class CustomPattern(BaseModel):
    name: str = Field(min_length=1, max_length=60)
    pattern: str = Field(min_length=1, max_length=500)


class RedactionPolicy(BaseModel):
    enabled: bool = True
    rules: list[Literal["email", "api_key", "credit_card", "phone", "ip_address"]] = ["api_key", "credit_card"]
    custom_patterns: list[CustomPattern] = []
    redact_keys: list[str] = ["password", "authorization", "api_key", "secret"]


class NotificationSettings(BaseModel):
    in_app: bool = True
    webhook_url: str | None = Field(default=None, max_length=500)
    email_recipients: list[EmailStr] = Field(default=[], max_length=20)

    @field_validator("webhook_url")
    @classmethod
    def _http_url(cls, v: str | None) -> str | None:
        if v is None or not v.strip():
            return None
        v = v.strip()
        parts = urlsplit(v)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise ValueError("Must be an http:// or https:// URL")
        return v


class ProjectSettings(BaseModel):
    redaction: RedactionPolicy = RedactionPolicy()
    retention_days: int = Field(default=30, ge=1, le=3650)
    # Evaluation runs (and their per-record results) finished longer ago than this are deleted. None keeps them forever.
    # Runs used as a baseline by an experiment or another run are always kept.
    evaluation_retention_days: int | None = Field(default=None, ge=1, le=3650)
    store_payloads: bool = True
    notifications: NotificationSettings = NotificationSettings()


class ApiKeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    scopes: list[Literal["ingest", "read", "prompts"]] = ["ingest", "read"]
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class ApiKeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    name: str
    prefix: str
    scopes: list[str]
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime | None
    revoked_at: datetime | None


class ApiKeyCreated(ApiKeyOut):
    key: str = Field(description="Shown exactly once. Store it securely.")


class ApiKeyRotate(BaseModel):
    grace_hours: int | None = Field(
        default=None, ge=0, le=24 * 30,
        description="How long the old key keeps working. 0 revokes it now. Defaults to API_KEY_ROTATION_GRACE_HOURS_DEFAULT.",
    )


class ApiKeyRotated(ApiKeyCreated):
    replaced: ApiKeyOut = Field(description="The previous key, with its new expiry (or revocation) time.")


class RetentionRunOut(BaseModel):
    deleted_traces: int
    cutoff: datetime
    details: dict[str, Any] = {}
