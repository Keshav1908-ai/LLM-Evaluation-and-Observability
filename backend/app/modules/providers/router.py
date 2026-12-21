from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from sqlalchemy import or_, select

from app.core.audit import audit_from_ctx
from app.core.deps import DbSession, ProjectContext, ProjectCtx, require
from app.core.errors import AppError
from app.core.permissions import Permission
from app.integrations.providers.base import ChatMessage, GenerationRequest, ProviderError
from app.integrations.providers.registry import PROVIDERS
from app.models import ModelCatalogEntry, ModelPricing, ProviderConnection
from app.modules.providers.schemas import (
    GenerateRequest,
    ModelOut,
    PricingCreate,
    PricingOut,
    ProviderCreate,
    ProviderOut,
    ProviderSpecOut,
    ProviderTestOut,
    ProviderUpdate,
)
from app.modules.providers.service import PricingService, ProviderService

router = APIRouter(tags=["providers"])

ManageProviders = Annotated[ProjectContext, Depends(require(Permission.PROVIDERS_MANAGE))]
ManagePricing = Annotated[ProjectContext, Depends(require(Permission.PRICING_MANAGE))]
Execute = Annotated[ProjectContext, Depends(require(Permission.PROMPTS_EXECUTE))]


class ProviderCallError(AppError):
    status_code = 502
    code = "provider_error"


def provider_out(c: ProviderConnection) -> ProviderOut:
    spec = PROVIDERS.get(c.provider)
    return ProviderOut(
        id=c.id, name=c.name, provider=c.provider, provider_label=spec.label if spec else c.provider,
        has_credentials=bool(c.encrypted_credentials), credential_hint=c.credential_hint, base_url=c.base_url,
        default_model=c.default_model, timeout_seconds=float(c.timeout_seconds), max_retries=c.max_retries,
        configuration=c.configuration or {}, status=c.status, last_checked_at=c.last_checked_at, last_error=c.last_error,
        last_latency_ms=c.last_latency_ms, created_at=c.created_at,
    )


def pricing_out(p: ModelPricing) -> PricingOut:
    return PricingOut(
        id=p.id, provider=p.provider, model_identifier=p.model_identifier, input_price_per_million=float(p.input_price_per_million),
        output_price_per_million=float(p.output_price_per_million), currency=p.currency, effective_at=p.effective_at,
        version=p.version, source=p.source, scope="project" if p.project_id else "global", created_at=p.created_at,
    )


@router.get("/providers/catalog", response_model=list[ProviderSpecOut])
async def provider_catalog() -> list[ProviderSpecOut]:
    return [
        ProviderSpecOut(
            key=s.key, label=s.label, requires_api_key=s.requires_api_key, requires_base_url=s.requires_base_url,
            default_base_url=s.default_base_url, supports_model_discovery=s.supports_model_discovery, supports_streaming=s.supports_streaming,
        )
        for s in PROVIDERS.values()
    ]


@router.get("/providers", response_model=list[ProviderOut])
async def list_providers(ctx: ProjectCtx, db: DbSession) -> list[ProviderOut]:
    return [provider_out(c) for c in await ProviderService(db).list(ctx.project_id)]


@router.post("/providers", response_model=ProviderOut, status_code=201)
async def create_provider(body: ProviderCreate, ctx: ManageProviders, db: DbSession) -> ProviderOut:
    conn = await ProviderService(db).create(ctx.project_id, ctx.principal.user_id, body.model_dump())
    audit_from_ctx(db, ctx, "provider.create", "provider_connection", conn.id, provider=conn.provider, name=conn.name)
    await db.commit()
    return provider_out(conn)


@router.get("/providers/{provider_id}", response_model=ProviderOut)
async def get_provider(provider_id: uuid.UUID, ctx: ProjectCtx, db: DbSession) -> ProviderOut:
    return provider_out(await ProviderService(db).get(ctx.project_id, provider_id))


@router.patch("/providers/{provider_id}", response_model=ProviderOut)
async def update_provider(provider_id: uuid.UUID, body: ProviderUpdate, ctx: ManageProviders, db: DbSession) -> ProviderOut:
    svc = ProviderService(db)
    conn = await svc.update(await svc.get(ctx.project_id, provider_id), body.model_dump(exclude_unset=True))
    audit_from_ctx(db, ctx, "provider.update", "provider_connection", conn.id, rotated_key=bool(body.api_key))
    await db.commit()
    return provider_out(conn)


@router.delete("/providers/{provider_id}", status_code=204)
async def delete_provider(provider_id: uuid.UUID, ctx: ManageProviders, db: DbSession) -> Response:
    conn = await ProviderService(db).get(ctx.project_id, provider_id)
    audit_from_ctx(db, ctx, "provider.delete", "provider_connection", conn.id, name=conn.name)
    await db.delete(conn)
    await db.commit()
    return Response(status_code=204)


@router.post("/providers/{provider_id}/test", response_model=ProviderTestOut)
async def test_provider(provider_id: uuid.UUID, ctx: ProjectCtx, db: DbSession) -> ProviderTestOut:
    ctx.require(Permission.PROMPTS_EXECUTE)
    svc = ProviderService(db)
    conn = await svc.get(ctx.project_id, provider_id)
    ok, latency, message, n = await svc.test(conn)
    await db.commit()
    return ProviderTestOut(ok=ok, status=conn.status, latency_ms=latency, message=message, models_available=n)


@router.get("/providers/{provider_id}/models", response_model=list[ModelOut])
async def discover_models(provider_id: uuid.UUID, ctx: ProjectCtx, db: DbSession) -> list[ModelOut]:
    ctx.require(Permission.PROMPTS_EXECUTE)
    svc = ProviderService(db)
    conn = await svc.get(ctx.project_id, provider_id)
    try:
        entries = await svc.discover_models(conn)
    except ProviderError as exc:
        raise ProviderCallError(f"Model discovery failed: {exc}", details=exc.to_dict()) from exc
    await db.commit()
    prices = await PricingService(db).current_by_model(ctx.project_id)
    return [_model_out(e, prices.get((e.provider, e.model_identifier))) for e in entries]


@router.post("/providers/{provider_id}/generate")
async def generate(provider_id: uuid.UUID, body: GenerateRequest, ctx: Execute, db: DbSession) -> dict:
    svc = ProviderService(db)
    conn = await svc.get(ctx.project_id, provider_id)
    model = body.model or conn.default_model
    if not model:
        raise AppError("No model specified and connection has no default model")
    req = GenerationRequest(
        model=model, messages=[ChatMessage(m.get("role", "user"), m.get("content", "")) for m in body.messages],  # type: ignore[arg-type]
        temperature=body.temperature, max_tokens=body.max_tokens,
    )
    try:
        result = await svc.adapter_for(conn).generate(req)
    except ProviderError as exc:
        raise ProviderCallError(str(exc), details=exc.to_dict()) from exc
    return {
        "text": result.text, "model": result.model, "provider": result.provider, "latency_ms": result.latency_ms,
        "input_tokens": result.usage.input_tokens, "output_tokens": result.usage.output_tokens, "simulated": result.simulated,
    }


# ---------------------------------------------------------------- model catalog & pricing


def _model_out(e: ModelCatalogEntry | None, p: ModelPricing | None, provider: str | None = None, model: str | None = None) -> ModelOut:
    return ModelOut(
        id=e.id if e else None,
        provider=e.provider if e else (provider or (p.provider if p else "")),
        model_identifier=e.model_identifier if e else (model or (p.model_identifier if p else "")),
        display_name=e.display_name if e else (model or (p.model_identifier if p else "")),
        context_window=e.context_window if e else None,
        capabilities=(e.capabilities or []) if e else [],
        source=e.source if e else "pricing",
        input_price_per_million=float(p.input_price_per_million) if p else None,
        output_price_per_million=float(p.output_price_per_million) if p else None,
        pricing_currency=p.currency if p else None,
        pricing_effective_at=p.effective_at if p else None,
        pricing_source=p.source if p else None,
        pricing_version=p.version if p else None,
        pricing_scope=("project" if p.project_id else "global") if p else None,
    )


@router.get("/models", response_model=list[ModelOut])
async def list_models(ctx: ProjectCtx, db: DbSession) -> list[ModelOut]:
    entries = (
        await db.scalars(
            select(ModelCatalogEntry)
            .where(or_(ModelCatalogEntry.project_id == ctx.project_id, ModelCatalogEntry.project_id.is_(None)))
            .order_by(ModelCatalogEntry.provider, ModelCatalogEntry.model_identifier)
        )
    ).all()
    prices = await PricingService(db).current_by_model(ctx.project_id)
    seen: set[tuple[str, str]] = set()
    out: list[ModelOut] = []
    for e in entries:
        key = (e.provider, e.model_identifier)
        if key in seen:
            continue
        seen.add(key)
        out.append(_model_out(e, prices.get(key)))
    for key, p in prices.items():
        if key not in seen:
            out.append(_model_out(None, p))
    return out


@router.get("/models/pricing", response_model=list[PricingOut])
async def pricing_history(ctx: ProjectCtx, db: DbSession, model: str | None = None) -> list[PricingOut]:
    return [pricing_out(p) for p in await PricingService(db).history(ctx.project_id, model)]


@router.post("/models/pricing", response_model=PricingOut, status_code=201)
async def add_pricing(body: PricingCreate, ctx: ManagePricing, db: DbSession) -> PricingOut:
    row = await PricingService(db).add_version(ctx.project_id, ctx.principal.user_id, body.model_dump())
    audit_from_ctx(db, ctx, "pricing.add_version", "model_pricing", row.id, model=row.model_identifier, version=row.version)
    await db.commit()
    return pricing_out(row)
