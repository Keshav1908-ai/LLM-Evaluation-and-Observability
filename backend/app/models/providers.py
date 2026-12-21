from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Index, Integer, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base, JSONType, Timestamps, UTCDateTime, UUIDPk, utcnow


class ProviderConnection(UUIDPk, Timestamps, Base):
    __tablename__ = "provider_connections"
    __table_args__ = (UniqueConstraint("project_id", "name", name="uq_provider_connection_name"),)

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(120))
    provider: Mapped[str] = mapped_column(String(40))  # openai | anthropic | gemini | ollama | openai_compatible | mock
    encrypted_credentials: Mapped[str | None] = mapped_column(Text, nullable=True)
    credential_hint: Mapped[str | None] = mapped_column(String(32), nullable=True)
    base_url: Mapped[str | None] = mapped_column(String(500), nullable=True)
    default_model: Mapped[str | None] = mapped_column(String(200), nullable=True)
    timeout_seconds: Mapped[float] = mapped_column(Numeric(8, 2), default=60)
    max_retries: Mapped[int] = mapped_column(Integer, default=2)
    configuration: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="unknown")  # unknown | healthy | failing
    last_checked_at: Mapped[datetime | None] = mapped_column(UTCDateTime(), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_latency_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)


class ModelCatalogEntry(UUIDPk, Base):
    """Known model metadata. project_id NULL = global catalog; provider_connection_id set when discovered."""

    __tablename__ = "models"
    __table_args__ = (
        UniqueConstraint("project_id", "provider", "model_identifier", name="uq_model_identity"),
        Index("ix_models_identifier", "model_identifier"),
    )

    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=True)
    provider_connection_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("provider_connections.id", ondelete="SET NULL"), nullable=True
    )
    provider: Mapped[str] = mapped_column(String(40))
    model_identifier: Mapped[str] = mapped_column(String(200))
    display_name: Mapped[str] = mapped_column(String(200))
    context_window: Mapped[int | None] = mapped_column(Integer, nullable=True)
    capabilities: Mapped[list[str]] = mapped_column(JSONType, default=list)
    source: Mapped[str] = mapped_column(String(40), default="catalog")  # catalog | discovered | manual
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)


class ModelPricing(UUIDPk, Base):
    """Versioned price list. Rows are never updated; a new row with a later effective_at supersedes."""

    __tablename__ = "model_pricing"
    __table_args__ = (
        Index("ix_model_pricing_lookup", "model_identifier", "effective_at"),
        UniqueConstraint("project_id", "provider", "model_identifier", "version", name="uq_model_pricing_version"),
    )

    project_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"), nullable=True)
    provider: Mapped[str] = mapped_column(String(40))
    model_identifier: Mapped[str] = mapped_column(String(200))
    input_price_per_million: Mapped[Decimal] = mapped_column(Numeric(14, 6))
    output_price_per_million: Mapped[Decimal] = mapped_column(Numeric(14, 6))
    currency: Mapped[str] = mapped_column(String(8), default="USD")
    effective_at: Mapped[datetime] = mapped_column(UTCDateTime())
    version: Mapped[int] = mapped_column(Integer, default=1)
    source: Mapped[str] = mapped_column(String(300), default="manual")
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_by: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime(), default=utcnow)
