from __future__ import annotations

import json
import time
import uuid
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import APIRouter, Depends, Response
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from app.core.audit import audit_from_ctx
from app.core.deps import DbSession, ProjectContext, ProjectCtx, require
from app.core.errors import ValidationAppError
from app.core.permissions import Permission
from app.integrations.providers.base import ProviderError
from app.models import PromptVersion, User
from app.modules.prompts.schemas import (
    ActivateRequest,
    DiffOut,
    ExecuteRequest,
    ExecuteResponse,
    Message,
    PromptCreate,
    PromptDetail,
    PromptOut,
    PromptUpdate,
    VersionCreate,
    VersionOut,
)
from app.modules.prompts.service import PromptService, build_request, prompt_out, version_out
from app.modules.prompts.templating import MissingVariablesError, diff_versions, render_messages
from app.modules.providers.service import ProviderService

router = APIRouter(prefix="/prompts", tags=["prompts"])

Write = Annotated[ProjectContext, Depends(require(Permission.PROMPTS_WRITE))]
Execute = Annotated[ProjectContext, Depends(require(Permission.PROMPTS_EXECUTE))]


async def _email(db: DbSession, user_id: uuid.UUID | None) -> str | None:
    if user_id is None:
        return None
    u = await db.get(User, user_id)
    return u.email if u else None


async def _detail(db: DbSession, svc: PromptService, prompt) -> PromptDetail:  # type: ignore[no-untyped-def]
    active = await svc.version(prompt) if prompt.latest_version_number else None
    base = prompt_out(prompt, active, await _email(db, prompt.created_by))
    return PromptDetail(**base.model_dump(), active_version=version_out(active, prompt, await _email(db, active.created_by)) if active else None)


@router.get("", response_model=list[PromptOut])
async def list_prompts(ctx: ProjectCtx, db: DbSession, q: str | None = None, tag: str | None = None) -> list[PromptOut]:
    return [prompt_out(p, v, e) for p, v, e in await PromptService(db).list(ctx.project_id, q, tag)]


@router.post("", response_model=PromptDetail, status_code=201)
async def create_prompt(body: PromptCreate, ctx: Write, db: DbSession) -> PromptDetail:
    svc = PromptService(db)
    await svc.validate_config(ctx.project_id, body.model_configuration)
    data = body.model_dump()
    data["messages"] = [m.model_dump() for m in body.messages]
    data["model_configuration"] = body.model_configuration.model_dump()
    prompt, _ = await svc.create(ctx.project_id, ctx.principal.user_id, data)
    audit_from_ctx(db, ctx, "prompt.create", "prompt", prompt.id, name=prompt.name)
    await db.commit()
    return await _detail(db, svc, prompt)


@router.get("/{prompt_ref}", response_model=PromptDetail)
async def get_prompt(prompt_ref: str, ctx: ProjectCtx, db: DbSession) -> PromptDetail:
    svc = PromptService(db)
    return await _detail(db, svc, await svc.get(ctx.project_id, prompt_ref))


@router.patch("/{prompt_ref}", response_model=PromptDetail)
async def update_prompt(prompt_ref: str, body: PromptUpdate, ctx: Write, db: DbSession) -> PromptDetail:
    svc = PromptService(db)
    prompt = await svc.get(ctx.project_id, prompt_ref)
    if body.description is not None:
        prompt.description = body.description
    if body.tags is not None:
        prompt.tags = sorted(set(body.tags))
    await db.commit()
    return await _detail(db, svc, prompt)


@router.delete("/{prompt_ref}", status_code=204)
async def delete_prompt(prompt_ref: str, ctx: Write, db: DbSession) -> Response:
    prompt = await PromptService(db).get(ctx.project_id, prompt_ref)
    audit_from_ctx(db, ctx, "prompt.delete", "prompt", prompt.id, name=prompt.name)
    prompt.active_version_id = None
    await db.flush()
    await db.delete(prompt)
    await db.commit()
    return Response(status_code=204)


@router.get("/{prompt_ref}/versions", response_model=list[VersionOut])
async def list_versions(prompt_ref: str, ctx: ProjectCtx, db: DbSession) -> list[VersionOut]:
    prompt = await PromptService(db).get(ctx.project_id, prompt_ref)
    rows = (
        await db.execute(
            select(PromptVersion, User.email)
            .outerjoin(User, User.id == PromptVersion.created_by)
            .where(PromptVersion.prompt_id == prompt.id)
            .order_by(PromptVersion.version_number.desc())
        )
    ).all()
    return [version_out(v, prompt, e) for v, e in rows]


@router.post("/{prompt_ref}/versions", response_model=VersionOut, status_code=201)
async def create_version(prompt_ref: str, body: VersionCreate, ctx: Write, db: DbSession) -> VersionOut:
    svc = PromptService(db)
    prompt = await svc.get(ctx.project_id, prompt_ref)
    await svc.validate_config(ctx.project_id, body.model_configuration)
    v = await svc.add_version(
        prompt, ctx.principal.user_id, [m.model_dump() for m in body.messages], body.model_configuration.model_dump(),
        body.commit_message, body.activate,
    )
    audit_from_ctx(db, ctx, "prompt.version_create", "prompt_version", v.id, prompt=prompt.name, version=v.version_number)
    await db.commit()
    return version_out(v, prompt, await _email(db, ctx.principal.user_id))


@router.get("/{prompt_ref}/versions/{number}", response_model=VersionOut)
async def get_version(prompt_ref: str, number: int, ctx: ProjectCtx, db: DbSession) -> VersionOut:
    svc = PromptService(db)
    prompt = await svc.get(ctx.project_id, prompt_ref)
    v = await svc.version(prompt, number=number)
    return version_out(v, prompt, await _email(db, v.created_by))


@router.post("/{prompt_ref}/activate", response_model=PromptDetail)
async def activate_version(prompt_ref: str, body: ActivateRequest, ctx: Write, db: DbSession) -> PromptDetail:
    """Rollback / promote: point the active label at any existing version. History is never deleted."""
    svc = PromptService(db)
    prompt = await svc.get(ctx.project_id, prompt_ref)
    v = await svc.version(prompt, version_id=body.version_id)
    prompt.active_version_id = v.id
    audit_from_ctx(db, ctx, "prompt.activate", "prompt_version", v.id, prompt=prompt.name, version=v.version_number)
    await db.commit()
    return await _detail(db, svc, prompt)


@router.get("/{prompt_ref}/diff", response_model=DiffOut)
async def diff(prompt_ref: str, ctx: ProjectCtx, db: DbSession, from_version: int, to_version: int) -> DiffOut:
    svc = PromptService(db)
    prompt = await svc.get(ctx.project_id, prompt_ref)
    a = await svc.version(prompt, number=from_version)
    b = await svc.version(prompt, number=to_version)
    d = diff_versions(
        {"messages": a.messages, "model_configuration": a.model_configuration},
        {"messages": b.messages, "model_configuration": b.model_configuration},
    )
    return DiffOut(from_version=from_version, to_version=to_version, **d)


@router.post("/{prompt_ref}/execute", response_model=ExecuteResponse)
async def execute(prompt_ref: str, body: ExecuteRequest, ctx: Execute, db: DbSession) -> ExecuteResponse:
    svc = PromptService(db)
    prompt = await svc.get(ctx.project_id, prompt_ref)
    version = await svc.version(prompt, version_id=body.version_id)
    try:
        rendered = render_messages(version.messages, body.variables)
    except MissingVariablesError as exc:
        raise ValidationAppError(str(exc), details={"missing": exc.missing}, code="missing_variables") from exc
    overrides = body.overrides.model_dump(exclude_none=True) if body.overrides else {}
    overrides.pop("provider_connection_id", None)
    results = await svc.execute(
        ctx.project, version, rendered, [(t.provider_connection_id, t.model) for t in body.targets], overrides,
        body.environment, body.record_trace, prompt.name,
    )
    return ExecuteResponse(version_id=version.id, version_number=version.version_number, rendered_messages=[Message(**m) for m in rendered], results=results)


@router.post("/{prompt_ref}/execute/stream")
async def execute_stream(prompt_ref: str, body: ExecuteRequest, ctx: Execute, db: DbSession) -> StreamingResponse:
    """Server-sent events for a single target: `delta` events, then a final `done` event with usage/latency."""
    svc = PromptService(db)
    prompt = await svc.get(ctx.project_id, prompt_ref)
    version = await svc.version(prompt, version_id=body.version_id)
    try:
        rendered = render_messages(version.messages, body.variables)
    except MissingVariablesError as exc:
        raise ValidationAppError(str(exc), details={"missing": exc.missing}, code="missing_variables") from exc
    cfg = {**(version.model_configuration or {}), **(body.overrides.model_dump(exclude_none=True) if body.overrides else {})}
    if body.targets:
        conn_id, model = body.targets[0].provider_connection_id, body.targets[0].model
    else:
        if not cfg.get("provider_connection_id"):
            raise ValidationAppError("No provider configured for this version")
        conn_id, model = uuid.UUID(str(cfg["provider_connection_id"])), cfg.get("model")
    psvc = ProviderService(db)
    conn = await psvc.get(ctx.project_id, conn_id)
    model = model or conn.default_model
    if not model:
        raise ValidationAppError("No model selected")
    adapter = psvc.adapter_for(conn)
    request = build_request(rendered, cfg, model)

    async def events() -> AsyncIterator[str]:
        start = time.perf_counter()
        ttft = None
        usage = None
        try:
            async for chunk in adapter.generate_stream(request):
                if chunk.delta:
                    if ttft is None:
                        ttft = int((time.perf_counter() - start) * 1000)
                    yield f"event: delta\ndata: {json.dumps({'text': chunk.delta})}\n\n"
                if chunk.usage:
                    usage = chunk.usage
        except ProviderError as exc:
            yield f"event: error\ndata: {json.dumps(exc.to_dict())}\n\n"
            return
        done = {
            "latency_ms": int((time.perf_counter() - start) * 1000),
            "time_to_first_token_ms": ttft,
            "input_tokens": usage.input_tokens if usage else None,
            "output_tokens": usage.output_tokens if usage else None,
            "model": model,
            "provider": conn.provider,
            "simulated": conn.provider == "mock",
        }
        yield f"event: done\ndata: {json.dumps(done)}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
