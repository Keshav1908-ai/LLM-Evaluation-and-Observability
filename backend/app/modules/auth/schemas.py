from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, field_validator


def _password_strength(v: str) -> str:
    if len(v) < 10:
        raise ValueError("Password must be at least 10 characters")
    classes = sum([any(c.islower() for c in v), any(c.isupper() for c in v), any(c.isdigit() for c in v), any(not c.isalnum() for c in v)])
    if classes < 3:
        raise ValueError("Password must mix at least three of: lowercase, uppercase, digits, symbols")
    return v


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(max_length=200)
    full_name: str = Field(default="", max_length=200)

    @field_validator("password")
    @classmethod
    def _strong(cls, v: str) -> str:
        return _password_strength(v)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str = Field(max_length=200)


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    password: str = Field(max_length=200)

    @field_validator("password")
    @classmethod
    def _strong(cls, v: str) -> str:
        return _password_strength(v)


class ChangePasswordRequest(BaseModel):
    current_password: str
    new_password: str = Field(max_length=200)

    @field_validator("new_password")
    @classmethod
    def _strong(cls, v: str) -> str:
        return _password_strength(v)


class Preferences(BaseModel):
    theme: Literal["dark", "light", "system"] | None = None
    default_project_id: uuid.UUID | None = None
    sidebar_collapsed: bool | None = None


class UpdateMeRequest(BaseModel):
    full_name: str | None = Field(default=None, max_length=200)
    preferences: Preferences | None = None


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    email: str
    full_name: str
    is_superuser: bool
    preferences: dict[str, Any]
    created_at: datetime


class MembershipOut(BaseModel):
    organization_id: uuid.UUID
    organization_name: str
    organization_slug: str
    role: str


class MeOut(BaseModel):
    user: UserOut
    memberships: list[MembershipOut]
    csrf_token: str | None = None


class ForgotPasswordOut(BaseModel):
    message: str
    # Only populated when EXPOSE_RESET_TOKENS=true (local development without a mailer).
    dev_reset_token: str | None = None
