from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import decrypt_json, encrypt_json, mask_secret
from app.core.database import utcnow
from app.core.errors import ConflictError, NotFoundError, ValidationAppError
from app.integrations.providers.base import ProviderAdapter, ProviderConfig
from app.integrations.providers.registry import PROVIDERS, build_adapter
from app.models import ModelCatalogEntry, ModelPricing, ProviderConnection
from app.modules.providers.pricing import DEFAULT_PRICE_SOURCE, DEFAULT_PRICES

# Test hook: integration tests inject an httpx MockTransport here.
_transport_override: Any = None


def set_transport_override(transport: Any) -> None:
    global _transport_override
    _transport_override = transport


class ProviderService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get(self, project_id: uuid.UUID, connection_id: uuid.UUID) -> ProviderConnection:
        conn = await self.db.get(ProviderConnection, connection_id)
        if conn is None or conn.project_id != project_id:
            raise NotFoundError("Provider connection not found")
        return conn

    async def list(self, project_id: uuid.UUID) -> list[ProviderConnection]:
        return list(
            (await self.db.scalars(select(ProviderConnection).where(ProviderConnection.project_id == project_id).order_by(ProviderConnection.created_at))).all()
        )

    async def create(self, project_id: uuid.UUID, actor: uuid.UUID | None, data: dict[str, Any]) -> ProviderConnection:
        spec = PROVIDERS[data["provider"]]
        if spec.requires_api_key and not data.get("api_key"):
            raise ValidationAppError(f"{spec.label} requires an API key")
        if spec.requires_base_url and not data.get("base_url"):
            raise ValidationAppError(f"{spec.label} requires a base URL")
        if await self.db.scalar(select(ProviderConnection.id).where(ProviderConnection.project_id == project_id, ProviderConnection.name == data["name"])):
            raise ConflictError("A provider connection with this name already exists")
        api_key = data.pop("api_key", None)
        conn = ProviderConnection(
            project_id=project_id,
            name=data["name"],
            provider=data["provider"],
            base_url=str(data["base_url"]).rstrip("/") if data.get("base_url") else None,
            default_model=data.get("default_model"),
            timeout_seconds=data.get("timeout_seconds", 60),
            max_retries=data.get("max_retries", 2),
            configuration=data.get("configuration") or {},
            created_by=actor,
        )
        self._set_key(conn, api_key)
        self.db.add(conn)
        await self.db.flush()
        return conn

    def _set_key(self, conn: ProviderConnection, api_key: str | None) -> None:
        if api_key:
            conn.encrypted_credentials = encrypt_json({"api_key": api_key})
            conn.credential_hint = mask_secret(api_key)

    async def update(self, conn: ProviderConnection, data: dict[str, Any]) -> ProviderConnection:
        if "api_key" in data and data["api_key"]:
            self._set_key(conn, data.pop("api_key"))
            conn.status = "unknown"
        data.pop("api_key", None)
        for field in ("name", "default_model", "timeout_seconds", "max_retries", "configuration"):
            if data.get(field) is not None:
                setattr(conn, field, data[field])
        if data.get("base_url") is not None:
            conn.base_url = str(data["base_url"]).rstrip("/")
        return conn

    def config_for(self, conn: ProviderConnection) -> ProviderConfig:
        creds = decrypt_json(conn.encrypted_credentials)
        return ProviderConfig(
            provider=conn.provider,
            api_key=creds.get("api_key"),
            base_url=conn.base_url,
            default_model=conn.default_model,
            timeout_seconds=float(conn.timeout_seconds or 60),
            max_retries=int(conn.max_retries or 0),
            options=dict(conn.configuration or {}),
        )

    def adapter_for(self, conn: ProviderConnection) -> ProviderAdapter:
        return build_adapter(self.config_for(conn), transport=_transport_override)

    async def test(self, conn: ProviderConnection) -> tuple[bool, int, str, int | None]:
        result = await self.adapter_for(conn).health_check()
        conn.status = "healthy" if result.ok else "failing"
        conn.last_checked_at = utcnow()
        conn.last_error = None if result.ok else result.message[:1000]
        conn.last_latency_ms = result.latency_ms
        return result.ok, result.latency_ms, result.message, result.models_available

    async def discover_models(self, conn: ProviderConnection) -> list[ModelCatalogEntry]:
        models = await self.adapter_for(conn).list_models()
        existing = {
            m.model_identifier: m
            for m in (
                await self.db.scalars(
                    select(ModelCatalogEntry).where(ModelCatalogEntry.project_id == conn.project_id, ModelCatalogEntry.provider == conn.provider)
                )
            ).all()
        }
        out = []
        for info in models[:500]:
            entry = existing.get(info.id)
            if entry is None:
                entry = ModelCatalogEntry(
                    project_id=conn.project_id, provider_connection_id=conn.id, provider=conn.provider, model_identifier=info.id,
                    display_name=info.display_name or info.id, context_window=info.context_window,
                    capabilities=info.capabilities, source="discovered",
                )
                self.db.add(entry)
            else:
                entry.context_window = info.context_window or entry.context_window
                entry.provider_connection_id = conn.id
            out.append(entry)
        return out


class PricingService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def add_version(self, project_id: uuid.UUID | None, actor: uuid.UUID | None, data: dict[str, Any]) -> ModelPricing:
        current = await self.db.scalar(
            select(func.max(ModelPricing.version)).where(
                ModelPricing.provider == data["provider"],
                ModelPricing.model_identifier == data["model_identifier"],
                ModelPricing.project_id == project_id if project_id else ModelPricing.project_id.is_(None),
            )
        )
        row = ModelPricing(
            project_id=project_id,
            provider=data["provider"],
            model_identifier=data["model_identifier"],
            input_price_per_million=Decimal(str(data["input_price_per_million"])),
            output_price_per_million=Decimal(str(data["output_price_per_million"])),
            currency=data.get("currency", "USD").upper(),
            effective_at=data.get("effective_at") or utcnow(),
            version=(current or 0) + 1,
            source=data.get("source") or "manual",
            created_by=actor,
        )
        self.db.add(row)
        await self.db.flush()
        return row

    async def history(self, project_id: uuid.UUID, model: str | None = None) -> list[ModelPricing]:
        q = select(ModelPricing).where(or_(ModelPricing.project_id == project_id, ModelPricing.project_id.is_(None)))
        if model:
            q = q.where(ModelPricing.model_identifier == model)
        return list((await self.db.scalars(q.order_by(ModelPricing.model_identifier, ModelPricing.effective_at.desc()))).all())

    async def current_by_model(self, project_id: uuid.UUID, at: datetime | None = None) -> dict[tuple[str, str], ModelPricing]:
        at = at or utcnow()
        out: dict[tuple[str, str], ModelPricing] = {}
        for row in await self.history(project_id):
            if row.effective_at > at or not row.is_active:
                continue
            key = (row.provider, row.model_identifier)
            prev = out.get(key)
            # project-scoped beats global; otherwise latest effective wins
            if prev is None or (row.project_id is not None and prev.project_id is None) or (
                (row.project_id is None) == (prev.project_id is None) and row.effective_at > prev.effective_at
            ):
                out[key] = row
        return out


async def ensure_global_catalog(db: AsyncSession) -> None:
    """Idempotently install the global model catalog and sample price list."""
    have = {
        (m.provider, m.model_identifier)
        for m in (await db.scalars(select(ModelCatalogEntry).where(ModelCatalogEntry.project_id.is_(None)))).all()
    }
    priced = {
        (p.provider, p.model_identifier)
        for p in (await db.scalars(select(ModelPricing).where(ModelPricing.project_id.is_(None)))).all()
    }
    effective = datetime(2025, 1, 1, tzinfo=utcnow().tzinfo)
    for provider, model, inp, out, ctx in DEFAULT_PRICES:
        if (provider, model) not in have:
            caps = ["chat", "simulated"] if provider == "mock" else ["chat"]
            db.add(ModelCatalogEntry(project_id=None, provider=provider, model_identifier=model, display_name=model, context_window=ctx, capabilities=caps, source="catalog"))
        if (provider, model) not in priced:
            db.add(
                ModelPricing(
                    project_id=None, provider=provider, model_identifier=model,
                    input_price_per_million=Decimal(str(inp)), output_price_per_million=Decimal(str(out)),
                    currency="USD", effective_at=effective, version=1, source=DEFAULT_PRICE_SOURCE,
                )
            )
    await db.commit()
