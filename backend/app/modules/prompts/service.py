from __future__ import annotations

import asyncio
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import utcnow
from app.core.errors import ConflictError, NotFoundError, ValidationAppError
from app.integrations.providers.base import ChatMessage, GenerationRequest, GenerationResult, ProviderError
from app.models import Project, Prompt, PromptVersion, User
from app.modules.prompts.schemas import ExecutionOut, Message, ModelConfiguration, PromptOut, VersionOut
from app.modules.prompts.templating import content_hash, extract_variables
from app.modules.providers.pricing import PricingResolver, estimate_cost
from app.modules.providers.service import ProviderService
from app.modules.tracing.ingestion import TraceIngestionService
from app.modules.tracing.schemas import ErrorIn, SpanIn, TraceIn


def build_request(messages: list[dict[str, str]], cfg: dict[str, Any], model: str) -> GenerationRequest:
    return GenerationRequest(
        model=model,
        messages=[ChatMessage(m["role"], m["content"]) for m in messages],  # type: ignore[arg-type]
        temperature=cfg.get("temperature"),
        max_tokens=cfg.get("max_tokens"),
        top_p=cfg.get("top_p"),
        stop=cfg.get("stop"),
        response_format=cfg.get("response_format") or "text",
    )


class PromptService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get(self, project_id: uuid.UUID, prompt_ref: str) -> Prompt:
        q = select(Prompt).where(Prompt.project_id == project_id)
        try:
            q = q.where(or_(Prompt.id == uuid.UUID(prompt_ref), Prompt.name == prompt_ref))
        except ValueError:
            q = q.where(Prompt.name == prompt_ref)
        prompt = await self.db.scalar(q)
        if prompt is None:
            raise NotFoundError("Prompt not found")
        return prompt

    async def version(self, prompt: Prompt, version_id: uuid.UUID | None = None, number: int | None = None) -> PromptVersion:
        q = select(PromptVersion).where(PromptVersion.prompt_id == prompt.id)
        if version_id:
            q = q.where(PromptVersion.id == version_id)
        elif number is not None:
            q = q.where(PromptVersion.version_number == number)
        elif prompt.active_version_id:
            q = q.where(PromptVersion.id == prompt.active_version_id)
        else:
            q = q.order_by(PromptVersion.version_number.desc()).limit(1)
        v = await self.db.scalar(q)
        if v is None:
            raise NotFoundError("Prompt version not found")
        return v

    async def validate_config(self, project_id: uuid.UUID, cfg: ModelConfiguration) -> None:
        if cfg.provider_connection_id:
            await ProviderService(self.db).get(project_id, cfg.provider_connection_id)

    async def create(self, project_id: uuid.UUID, actor: uuid.UUID | None, data: dict[str, Any]) -> tuple[Prompt, PromptVersion]:
        if await self.db.scalar(select(Prompt.id).where(Prompt.project_id == project_id, Prompt.name == data["name"])):
            raise ConflictError("A prompt with this name already exists")
        prompt = Prompt(
            project_id=project_id, name=data["name"], description=data.get("description", ""),
            tags=sorted(set(data.get("tags") or [])), created_by=actor,
        )
        self.db.add(prompt)
        await self.db.flush()
        version = await self.add_version(prompt, actor, data["messages"], data["model_configuration"], data.get("commit_message", ""), True)
        return prompt, version

    async def add_version(
        self, prompt: Prompt, actor: uuid.UUID | None, messages: list[dict[str, str]], cfg: dict[str, Any], commit_message: str, activate: bool
    ) -> PromptVersion:
        cfg = {k: (str(v) if isinstance(v, uuid.UUID) else v) for k, v in cfg.items() if v is not None}
        digest = content_hash(messages, cfg)
        latest = await self.db.scalar(
            select(PromptVersion).where(PromptVersion.prompt_id == prompt.id).order_by(PromptVersion.version_number.desc()).limit(1)
        )
        if latest is not None and latest.content_hash == digest:
            raise ConflictError("No changes compared to the latest version", code="no_changes")
        number = (prompt.latest_version_number or 0) + 1
        version = PromptVersion(
            prompt_id=prompt.id, version_number=number, messages=messages, variables=extract_variables(messages),
            model_configuration=cfg, commit_message=commit_message, content_hash=digest, created_by=actor,
        )
        self.db.add(version)
        await self.db.flush()
        prompt.latest_version_number = number
        if activate or prompt.active_version_id is None:
            prompt.active_version_id = version.id
        prompt.updated_at = utcnow()
        return version

    async def list(self, project_id: uuid.UUID, q: str | None, tag: str | None) -> list[tuple[Prompt, PromptVersion | None, str | None]]:
        stmt = (
            select(Prompt, PromptVersion, User.email)
            .outerjoin(PromptVersion, PromptVersion.id == Prompt.active_version_id)
            .outerjoin(User, User.id == Prompt.created_by)
            .where(Prompt.project_id == project_id)
            .order_by(Prompt.updated_at.desc())
        )
        if q:
            like = f"%{q.lower()}%"
            stmt = stmt.where(or_(func.lower(Prompt.name).like(like), func.lower(Prompt.description).like(like)))
        rows = list((await self.db.execute(stmt)).all())
        if tag:
            rows = [r for r in rows if tag in (r[0].tags or [])]
        return rows

    # ------------------------------------------------------------------ execution

    async def execute(
        self,
        project: Project,
        version: PromptVersion,
        rendered: list[dict[str, str]],
        targets: list[tuple[uuid.UUID, str | None]],
        overrides: dict[str, Any],
        environment: str,
        record_trace: bool,
        prompt_name: str,
    ) -> list[ExecutionOut]:
        cfg = {**(version.model_configuration or {}), **{k: v for k, v in overrides.items() if v is not None}}
        if not targets:
            conn_id = cfg.get("provider_connection_id")
            if not conn_id:
                raise ValidationAppError("No provider configured for this version; choose a target model")
            targets = [(uuid.UUID(str(conn_id)), cfg.get("model"))]
        psvc = ProviderService(self.db)
        conns = [await psvc.get(project.id, cid) for cid, _ in targets]
        pricing = await PricingResolver.load(self.db, project.id)

        async def run_one(conn, model):  # type: ignore[no-untyped-def]
            model = model or conn.default_model
            if not model:
                return conn, None, None, ValidationAppError(f"No model for connection '{conn.name}'")
            started = utcnow()
            try:
                result = await psvc.adapter_for(conn).generate(build_request(rendered, cfg, model))
                return conn, model, (started, result), None
            except ProviderError as exc:
                return conn, model, (started, None), exc

        outcomes = await asyncio.gather(*(run_one(c, m) for c, (_, m) in zip(conns, targets, strict=True)))
        results: list[ExecutionOut] = []
        traces: list[TraceIn] = []
        for conn, model, timing, err in outcomes:
            if model is None:
                results.append(ExecutionOut(provider_connection_id=conn.id, provider=conn.provider, model="", output=None, latency_ms=None,
                                            time_to_first_token_ms=None, input_tokens=None, output_tokens=None, estimated_cost=None,
                                            simulated=False, error={"category": "configuration", "message": str(err)}, trace_id=None))
                continue
            started, result = timing
            res: GenerationResult | None = result
            cost = None
            if res is not None:
                quote = pricing.quote(model, started, conn.provider)
                c = estimate_cost(res.usage.input_tokens, res.usage.output_tokens, quote)
                cost = float(c) if c is not None else None
            trace_id = uuid.uuid4().hex
            error = err.to_dict() if isinstance(err, ProviderError) else None
            results.append(
                ExecutionOut(
                    provider_connection_id=conn.id, provider=conn.provider, model=model, output=res.text if res else None,
                    latency_ms=res.latency_ms if res else None, time_to_first_token_ms=res.time_to_first_token_ms if res else None,
                    input_tokens=res.usage.input_tokens if res else None, output_tokens=res.usage.output_tokens if res else None,
                    estimated_cost=cost, simulated=bool(res and res.simulated), error=error,
                    trace_id=trace_id if record_trace else None,
                )
            )
            if record_trace:
                end = started + timedelta(milliseconds=res.latency_ms if res else 0)
                traces.append(
                    TraceIn(
                        trace_id=trace_id, name=f"prompt:{prompt_name}", environment=environment,
                        start_time=started, end_time=end, input={"messages": rendered}, output=res.text if res else None,
                        tags=["playground", f"prompt:{prompt_name}"] + (["simulated"] if res and res.simulated else []),
                        metadata={"prompt_version": version.version_number, "provider_connection": conn.name},
                        prompt_version_id=version.id,
                        spans=[
                            SpanIn(
                                span_id="gen", name=f"{conn.provider}.generate", type="llm", provider=conn.provider, model=model,
                                input={"messages": rendered, "parameters": {k: cfg.get(k) for k in ("temperature", "max_tokens", "top_p")}},
                                output=res.text if res else None, start_time=started, end_time=end,
                                time_to_first_token_ms=res.time_to_first_token_ms if res else None,
                                input_tokens=res.usage.input_tokens if res else None, output_tokens=res.usage.output_tokens if res else None,
                                status="error" if err else "ok",
                                error=ErrorIn(type=type(err).__name__, message=str(err), category=getattr(err, "category", None)) if err else None,
                                metadata={"simulated": True} if res and res.simulated else {},
                            )
                        ],
                    )
                )
        if traces:
            await TraceIngestionService(self.db, project, source="playground").ingest(traces, commit=False)
        await self.db.commit()
        return results


def version_out(v: PromptVersion, prompt: Prompt, email: str | None = None) -> VersionOut:
    return VersionOut(
        id=v.id, prompt_id=v.prompt_id, version_number=v.version_number, messages=[Message(**m) for m in v.messages],
        variables=v.variables or [], model_configuration=v.model_configuration or {}, commit_message=v.commit_message,
        status=v.status, created_by_email=email, created_at=v.created_at, is_active=prompt.active_version_id == v.id,
    )


def prompt_out(p: Prompt, active: PromptVersion | None, email: str | None) -> PromptOut:
    return PromptOut(
        id=p.id, name=p.name, description=p.description, tags=p.tags or [], active_version_id=p.active_version_id,
        active_version_number=active.version_number if active else None, latest_version_number=p.latest_version_number,
        variables=(active.variables or []) if active else [], model=(active.model_configuration or {}).get("model") if active else None,
        created_by_email=email, created_at=p.created_at, updated_at=p.updated_at,
    )
