from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field, HttpUrl

ProviderKey = Literal["openai", "anthropic", "gemini", "ollama", "openai_compatible", "mock"]


class ProviderCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    provider: ProviderKey
    api_key: str | None = Field(default=None, max_length=500, repr=False)
    base_url: HttpUrl | None = None
    default_model: str | None = Field(default=None, max_length=200)
    timeout_seconds: float = Field(default=60, gt=0, le=600)
    max_retries: int = Field(default=2, ge=0, le=10)
    configuration: dict[str, Any] = {}


class ProviderUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=120)
    api_key: str | None = Field(default=None, max_length=500, repr=False, description="Set to rotate; omit to keep")
    base_url: HttpUrl | None = None
    default_model: str | None = Field(default=None, max_length=200)
    timeout_seconds: float | None = Field(default=None, gt=0, le=600)
    max_retries: int | None = Field(default=None, ge=0, le=10)
    configuration: dict[str, Any] | None = None


class ProviderOut(BaseModel):
    """Credentials are never returned; only a masked hint like 'sk-…a1b2'."""

    id: uuid.UUID
    name: str
    provider: str
    provider_label: str
    has_credentials: bool
    credential_hint: str | None
    base_url: str | None
    default_model: str | None
    timeout_seconds: float
    max_retries: int
    configuration: dict[str, Any]
    status: str
    last_checked_at: datetime | None
    last_error: str | None
    last_latency_ms: int | None
    created_at: datetime


class ProviderTestOut(BaseModel):
    ok: bool
    status: str
    latency_ms: int
    message: str
    models_available: int | None


class ProviderSpecOut(BaseModel):
    key: str
    label: str
    requires_api_key: bool
    requires_base_url: bool
    default_base_url: str | None
    supports_model_discovery: bool
    supports_streaming: bool


class ModelOut(BaseModel):
    id: uuid.UUID | None
    provider: str
    model_identifier: str
    display_name: str
    context_window: int | None
    capabilities: list[str]
    source: str
    input_price_per_million: float | None
    output_price_per_million: float | None
    pricing_currency: str | None
    pricing_effective_at: datetime | None
    pricing_source: str | None
    pricing_version: int | None
    pricing_scope: Literal["project", "global"] | None


class PricingCreate(BaseModel):
    provider: str = Field(min_length=1, max_length=40)
    model_identifier: str = Field(min_length=1, max_length=200)
    input_price_per_million: float = Field(ge=0, le=100_000)
    output_price_per_million: float = Field(ge=0, le=100_000)
    currency: str = Field(default="USD", min_length=3, max_length=8)
    effective_at: datetime | None = None
    source: str = Field(default="manual", max_length=300)


class PricingOut(BaseModel):
    id: uuid.UUID
    provider: str
    model_identifier: str
    input_price_per_million: float
    output_price_per_million: float
    currency: str
    effective_at: datetime
    version: int
    source: str
    scope: Literal["project", "global"]
    created_at: datetime


class GenerateRequest(BaseModel):
    """Ad-hoc execution against a provider connection (used by the model playground)."""

    model: str | None = None
    messages: list[dict[str, str]] = Field(min_length=1)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: int | None = Field(default=None, ge=1, le=32_000)
