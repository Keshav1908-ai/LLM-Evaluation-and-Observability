from __future__ import annotations

import enum
import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, deferred, mapped_column

from app.core.database import Base, JSONType, UTCDateTime, UUIDPk, utcnow


class SpanType(enum.StrEnum):
    LLM = "llm"
    RETRIEVAL = "retrieval"
    TOOL = "tool"
    AGENT = "agent"
    EMBEDDING = "embedding"
    DATABASE = "database"
    CUSTOM = "custom"


class RunStatus(enum.StrEnum):
    OK = "ok"
    ERROR = "error"
    RUNNING = "running"


class Trace(UUIDPk, Base):
    __tablename__ = "traces"
    __table_args__ = (
        UniqueConstraint("project_id", "trace_identifier", name="uq_trace_identifier"),
        # Covering index for time-window analytics and the default trace list (newest first): the leading
        # (project_id, start_time) serves range scans; the remaining columns let aggregate queries skip the table.
        Index(
            "ix_traces_analytics", "project_id", "start_time", "status", "duration_ms", "environment", "primary_model",
            "primary_provider", "input_tokens", "output_tokens", "estimated_cost", "session_id", "is_demo",
        ),
        Index("ix_traces_project_status_start", "project_id", "status", "start_time"),
        Index("ix_traces_project_env_start", "project_id", "environment", "start_time"),
        Index("ix_traces_project_model", "project_id", "primary_model"),
        Index("ix_traces_session", "project_id", "session_id"),
        Index("ix_traces_request", "project_id", "request_id"),
    )

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    trace_identifier: Mapped[str] = mapped_column(String(128))
    name: Mapped[str] = mapped_column(String(300), default="trace")
    session_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    user_identifier: Mapped[str | None] = mapped_column(String(200), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(200), nullable=True)
    environment: Mapped[str] = mapped_column(String(60), default="production")
    status: Mapped[str] = mapped_column(String(20), default=RunStatus.OK)
    start_time: Mapped[datetime] = mapped_column(UTCDateTime())
    end_time: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input: Mapped[Any] = deferred(mapped_column(JSONType, nullable=True))
    output: Mapped[Any] = deferred(mapped_column(JSONType, nullable=True))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    total_tokens: Mapped[int] = mapped_column(Integer, default=0)
    estimated_cost: Mapped[Decimal] = mapped_column(Numeric(16, 8), default=0)
    primary_model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    primary_provider: Mapped[str | None] = mapped_column(String(40), nullable=True)
    span_count: Mapped[int] = mapped_column(Integer, default=0)
    error_count: Mapped[int] = mapped_column(Integer, default=0)
    tags: Mapped[list[str]] = mapped_column(JSONType, default=list)
    metadata_: Mapped[dict[str, Any]] = mapped_column("metadata", JSONType, default=dict)
    prompt_version_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("prompt_versions.id", ondelete="SET NULL"), nullable=True
    )
    source: Mapped[str] = mapped_column(String(20), default="sdk")  # sdk | rest | otel | playground | demo
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class Span(UUIDPk, Base):
    __tablename__ = "spans"
    __table_args__ = (
        UniqueConstraint("trace_id", "span_identifier", name="uq_span_identifier"),
        Index("ix_spans_trace", "trace_id"),
        # Covering index for span analytics (model health, slow spans): range scans never touch the
        # payload-heavy table rows.
        Index(
            "ix_spans_analytics", "project_id", "start_time", "type", "name", "duration_ms", "status", "model_identifier", "provider",
            "time_to_first_token_ms", "input_tokens", "output_tokens", "estimated_cost",
        ),
        Index("ix_spans_project_model_start", "project_id", "model_identifier", "start_time"),
        Index("ix_spans_project_type", "project_id", "type"),
    )

    trace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("traces.id", ondelete="CASCADE"))
    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    span_identifier: Mapped[str] = mapped_column(String(128))
    parent_span_identifier: Mapped[str | None] = mapped_column(String(128), nullable=True)
    parent_span_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("spans.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(300))
    type: Mapped[str] = mapped_column(String(20), default=SpanType.CUSTOM)
    provider: Mapped[str | None] = mapped_column(String(40), nullable=True)
    model_identifier: Mapped[str | None] = mapped_column(String(200), nullable=True)
    input: Mapped[Any] = deferred(mapped_column(JSONType, nullable=True))
    output: Mapped[Any] = deferred(mapped_column(JSONType, nullable=True))
    start_time: Mapped[datetime] = mapped_column(UTCDateTime())
    end_time: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    time_to_first_token_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    input_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    output_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    total_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    estimated_cost: Mapped[Decimal | None] = mapped_column(Numeric(16, 8), nullable=True)
    pricing_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("model_pricing.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(20), default=RunStatus.OK)
    error: Mapped[dict[str, Any] | None] = mapped_column(JSONType, nullable=True)
    metadata_: Mapped[dict[str, Any]] = mapped_column("metadata", JSONType, default=dict)
    level: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class TraceNote(UUIDPk, Base):
    """Free-form annotation on a trace (lightweight review workflow)."""

    __tablename__ = "trace_notes"

    trace_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("traces.id", ondelete="CASCADE"), index=True)
    author_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    body: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
