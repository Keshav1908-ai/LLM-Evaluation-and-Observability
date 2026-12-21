from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SpanTypeLiteral = Literal["llm", "retrieval", "tool", "agent", "embedding", "database", "custom"]
StatusLiteral = Literal["ok", "error", "running"]

_ID_PATTERN = r"^[A-Za-z0-9_\-:.]{1,128}$"


class ErrorIn(BaseModel):
    type: str | None = Field(default=None, max_length=200)
    message: str = Field(default="", max_length=10_000)
    category: str | None = Field(default=None, max_length=60, description="e.g. provider_error, timeout, validation")
    stack: str | None = Field(default=None, max_length=50_000)


class SpanIn(BaseModel):
    span_id: str = Field(pattern=_ID_PATTERN)
    parent_span_id: str | None = Field(default=None, pattern=_ID_PATTERN)
    name: str = Field(min_length=1, max_length=300)
    type: SpanTypeLiteral = "custom"
    provider: str | None = Field(default=None, max_length=40)
    model: str | None = Field(default=None, max_length=200)
    input: Any = None
    output: Any = None
    start_time: datetime
    end_time: datetime | None = None
    time_to_first_token_ms: int | None = Field(default=None, ge=0)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    status: StatusLiteral = "ok"
    error: ErrorIn | None = None
    metadata: dict[str, Any] = {}

    @model_validator(mode="after")
    def _check(self) -> SpanIn:
        if self.end_time and self.end_time < self.start_time:
            raise ValueError("end_time must not be before start_time")
        if self.error is not None and self.status == "ok":
            self.status = "error"
        return self


class TraceIn(BaseModel):
    trace_id: str = Field(default_factory=lambda: uuid.uuid4().hex, pattern=_ID_PATTERN)
    name: str = Field(default="trace", max_length=300)
    session_id: str | None = Field(default=None, max_length=200)
    user_id: str | None = Field(default=None, max_length=200)
    request_id: str | None = Field(default=None, max_length=200)
    environment: str = Field(default="production", max_length=60)
    status: StatusLiteral | None = None
    start_time: datetime | None = None
    end_time: datetime | None = None
    input: Any = None
    output: Any = None
    tags: list[str] = Field(default=[], max_length=50)
    metadata: dict[str, Any] = {}
    prompt_version_id: uuid.UUID | None = None
    spans: list[SpanIn] = Field(default=[], max_length=2000)

    @field_validator("tags")
    @classmethod
    def _tags(cls, v: list[str]) -> list[str]:
        return sorted({t.strip()[:60] for t in v if t and t.strip()})

    @model_validator(mode="after")
    def _check(self) -> TraceIn:
        if self.start_time is None and not self.spans:
            raise ValueError("A trace needs start_time or at least one span")
        ids = [s.span_id for s in self.spans]
        if len(ids) != len(set(ids)):
            raise ValueError("Duplicate span_id within trace")
        return self


class TraceBatchIn(BaseModel):
    traces: list[TraceIn] = Field(min_length=1)  # upper bound: settings.max_ingest_batch (router)


class IngestResult(BaseModel):
    accepted_traces: int
    accepted_spans: int
    trace_ids: list[str]
    redactions: int = 0


class SpanSummary(BaseModel):
    """Span without payloads (used in trees and waterfalls)."""

    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    span_identifier: str
    parent_span_identifier: str | None
    parent_span_id: uuid.UUID | None
    name: str
    type: str
    provider: str | None
    model_identifier: str | None
    start_time: datetime
    end_time: datetime | None
    duration_ms: int | None
    time_to_first_token_ms: int | None
    input_tokens: int | None
    output_tokens: int | None
    total_tokens: int | None
    estimated_cost: float | None
    status: str
    level: int
    self_time_ms: int | None = None
    has_error: bool = False


class SpanDetail(SpanSummary):
    trace_id: uuid.UUID
    input: Any = None
    output: Any = None
    error: dict[str, Any] | None = None
    metadata: dict[str, Any] = {}
    pricing: dict[str, Any] | None = None


class TraceSummary(BaseModel):
    id: uuid.UUID
    trace_identifier: str
    name: str
    session_id: str | None
    user_identifier: str | None
    request_id: str | None
    environment: str
    status: str
    start_time: datetime
    end_time: datetime | None
    duration_ms: int | None
    input_tokens: int
    output_tokens: int
    total_tokens: int
    estimated_cost: float
    primary_model: str | None
    primary_provider: str | None
    span_count: int
    error_count: int
    tags: list[str]
    source: str
    is_demo: bool


class TraceDetail(TraceSummary):
    input: Any = None
    output: Any = None
    metadata: dict[str, Any] = {}
    prompt_version_id: uuid.UUID | None = None
    spans: list[SpanSummary] = []


class TraceFacets(BaseModel):
    environments: list[str]
    models: list[str]
    providers: list[str]
    tags: list[str]
    span_types: list[str]


class NoteIn(BaseModel):
    body: str = Field(min_length=1, max_length=5000)


class NoteOut(BaseModel):
    id: uuid.UUID
    body: str
    author_email: str | None
    created_at: datetime
