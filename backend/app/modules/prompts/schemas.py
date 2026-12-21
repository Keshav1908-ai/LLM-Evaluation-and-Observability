from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, field_validator


class Message(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(max_length=100_000)


class ModelConfiguration(BaseModel):
    provider_connection_id: uuid.UUID | None = None
    model: str | None = Field(default=None, max_length=200)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1, le=64_000)
    top_p: float | None = Field(default=None, ge=0, le=1)
    stop: list[str] | None = Field(default=None, max_length=8)
    response_format: Literal["text", "json"] = "text"


class PromptCreate(BaseModel):
    name: str = Field(min_length=1, max_length=160, pattern=r"^[A-Za-z0-9_\-\. /]+$")
    description: str = Field(default="", max_length=5000)
    tags: list[str] = Field(default=[], max_length=20)
    messages: list[Message] = Field(min_length=1, max_length=50)
    model_configuration: ModelConfiguration = ModelConfiguration()
    commit_message: str = Field(default="Initial version", max_length=500)


class PromptUpdate(BaseModel):
    description: str | None = Field(default=None, max_length=5000)
    tags: list[str] | None = Field(default=None, max_length=20)


class VersionCreate(BaseModel):
    messages: list[Message] = Field(min_length=1, max_length=50)
    model_configuration: ModelConfiguration = ModelConfiguration()
    commit_message: str = Field(default="", max_length=500)
    activate: bool = True


class VersionOut(BaseModel):
    id: uuid.UUID
    prompt_id: uuid.UUID
    version_number: int
    messages: list[Message]
    variables: list[str]
    model_configuration: dict[str, Any]
    commit_message: str
    status: str
    created_by_email: str | None
    created_at: datetime
    is_active: bool


class PromptOut(BaseModel):
    id: uuid.UUID
    name: str
    description: str
    tags: list[str]
    active_version_id: uuid.UUID | None
    active_version_number: int | None
    latest_version_number: int
    variables: list[str]
    model: str | None
    created_by_email: str | None
    created_at: datetime
    updated_at: datetime


class PromptDetail(PromptOut):
    active_version: VersionOut | None


class ActivateRequest(BaseModel):
    version_id: uuid.UUID


class ExecutionTarget(BaseModel):
    provider_connection_id: uuid.UUID
    model: str | None = Field(default=None, max_length=200)


class ExecuteRequest(BaseModel):
    version_id: uuid.UUID | None = Field(default=None, description="Defaults to the active version")
    variables: dict[str, Any] = {}
    targets: list[ExecutionTarget] = Field(default=[], max_length=6, description="Empty = version's configured model")
    overrides: ModelConfiguration | None = None
    environment: str = Field(default="development", max_length=60)
    record_trace: bool = True

    @field_validator("variables")
    @classmethod
    def _size(cls, v: dict[str, Any]) -> dict[str, Any]:
        if len(str(v)) > 200_000:
            raise ValueError("variables too large")
        return v


class ExecutionOut(BaseModel):
    provider_connection_id: uuid.UUID
    provider: str
    model: str
    output: str | None
    latency_ms: int | None
    time_to_first_token_ms: int | None
    input_tokens: int | None
    output_tokens: int | None
    estimated_cost: float | None
    simulated: bool
    error: dict[str, Any] | None
    trace_id: str | None


class ExecuteResponse(BaseModel):
    version_id: uuid.UUID
    version_number: int
    rendered_messages: list[Message]
    results: list[ExecutionOut]


class DiffOut(BaseModel):
    from_version: int
    to_version: int
    lines: list[dict[str, Any]]
    config_changes: list[dict[str, Any]]
    stats: dict[str, int]
