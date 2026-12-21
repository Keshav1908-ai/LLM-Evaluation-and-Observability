from __future__ import annotations

import random
import uuid
from typing import Any

from sqlalchemy import delete, func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import get_settings
from app.core.database import utcnow
from app.core.errors import NotFoundError, ValidationAppError
from app.evaluation.engine import JUDGE_METRIC, record_variables
from app.evaluation.registry import REGISTRY
from app.jobs.queue import get_queue
from app.models import DatasetVersion, EvalStatus, EvaluationResult, EvaluationRun, Experiment, Prompt, PromptVersion, User
from app.modules.datasets.service import DatasetService
from app.modules.evaluations.schemas import EvaluationCreate, EvaluationOut
from app.modules.prompts.templating import MissingVariablesError, render_messages
from app.modules.providers.service import ProviderService


def headline(summary: dict[str, Any]) -> dict[str, Any] | None:
    """Compact per-variant figures for list views (first metric mean, p50 latency, cost)."""
    variants = (summary or {}).get("variants") or {}
    if not variants:
        return None
    out = {}
    for key, v in variants.items():
        metrics = {n: m.get("mean") for n, m in (v.get("metrics") or {}).items()}
        out[key] = {
            "label": v.get("label"), "metrics": metrics, "latency_p50": (v.get("latency_ms") or {}).get("p50"),
            "cost_total": (v.get("cost") or {}).get("total"), "failure_rate": v.get("failure_rate"),
        }
    return out


class EvaluationService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def get(self, project_id: uuid.UUID, run_id: uuid.UUID) -> EvaluationRun:
        run = await self.db.get(EvaluationRun, run_id)
        if run is None or run.project_id != project_id:
            raise NotFoundError("Evaluation run not found")
        return run

    async def build_configuration(self, project_id: uuid.UUID, body: EvaluationCreate) -> tuple[dict[str, Any], DatasetVersion, bool]:
        dsvc = DatasetService(self.db)
        dataset = await dsvc.get(project_id, body.dataset_id)
        if not dataset.latest_version_number:
            raise ValidationAppError("Dataset has no versions")
        dversion = await dsvc.get_version(dataset, body.dataset_version)
        if dversion.valid_count == 0:
            raise ValidationAppError("Dataset version has no valid records")

        metrics = []
        for m in body.metrics:
            if m.name == JUDGE_METRIC:
                if body.judge is None:
                    raise ValidationAppError("llm_judge requires a judge configuration")
                metrics.append({"name": m.name, "family": "judge", "version": "judge-1.0.0", "params": m.params,
                                "threshold": m.threshold if m.threshold is not None else 0.5, "weight": m.weight})
                continue
            spec = REGISTRY.get(m.name)
            if spec is None:
                raise ValidationAppError(f"Unknown metric '{m.name}'", details={"available": sorted([*REGISTRY, JUDGE_METRIC])})
            metrics.append({"name": m.name, "family": spec.family, "version": spec.version, "params": {**spec.default_params, **m.params},
                            "threshold": m.threshold if m.threshold is not None else spec.default_threshold, "weight": m.weight})
        if len({m["name"] for m in metrics}) != len(metrics):
            raise ValidationAppError("Duplicate metrics")

        psvc = ProviderService(self.db)
        prompt_versions: list[tuple[PromptVersion | None, Prompt | None]] = [(None, None)]
        if body.prompt_version_ids:
            prompt_versions = []
            for pv_id in body.prompt_version_ids:
                pv = await self.db.get(PromptVersion, pv_id)
                prompt = await self.db.get(Prompt, pv.prompt_id) if pv else None
                if pv is None or prompt is None or prompt.project_id != project_id:
                    raise ValidationAppError(f"Prompt version {pv_id} not found in this project")
                prompt_versions.append((pv, prompt))

        await self._check_prompt_variables(dversion, [(pv, p) for pv, p in prompt_versions if pv is not None and p is not None])

        variants = []
        simulated = False
        for pv, prompt in prompt_versions:
            for t in body.targets:
                conn = await psvc.get(project_id, t.provider_connection_id)
                model = t.model or conn.default_model
                if not model:
                    raise ValidationAppError(f"No model selected for connection '{conn.name}'")
                simulated = simulated or conn.provider == "mock"
                generation = dict((pv.model_configuration if pv else {}) or {})
                generation.pop("provider_connection_id", None)
                generation.pop("model", None)
                if t.temperature is not None:
                    generation["temperature"] = t.temperature
                if t.max_tokens is not None:
                    generation["max_tokens"] = t.max_tokens
                prompt_label = f"{prompt.name} v{pv.version_number}" if pv and prompt else "raw input"
                key = f"{pv.id if pv else 'raw'}::{conn.id}::{model}"
                variants.append({
                    "key": key, "label": t.label or f"{model} · {prompt_label}", "provider_connection_id": str(conn.id),
                    "connection_name": conn.name, "provider": conn.provider, "model": model, "generation": generation,
                    "prompt_version_id": str(pv.id) if pv else None, "prompt_name": prompt.name if prompt else None,
                    "prompt_version_number": pv.version_number if pv else None,
                })
        if len({v["key"] for v in variants}) != len(variants):
            raise ValidationAppError("Duplicate targets")

        judge = None
        if body.judge is not None:
            jconn = await psvc.get(project_id, body.judge.provider_connection_id)
            jmodel = body.judge.model or jconn.default_model
            if not jmodel:
                raise ValidationAppError("Judge model required")
            simulated = simulated or jconn.provider == "mock"
            judge = {"provider_connection_id": str(jconn.id), "provider": jconn.provider, "model": jmodel, "criteria": body.judge.criteria}

        config = {
            "dataset": {"dataset_id": str(dataset.id), "name": dataset.name, "version_number": dversion.version_number, "version_id": str(dversion.id)},
            "variants": variants,
            "metrics": metrics,
            "judge": judge,
            "concurrency": body.concurrency,
            "max_records": body.max_records,
            "regression": body.regression.model_dump(),
            "seed": random.randint(1, 2**31 - 1),
            "platform_version": get_settings().app_version,
            "created_at": utcnow().isoformat(),
        }
        return config, dversion, simulated

    async def _check_prompt_variables(self, dversion: DatasetVersion, prompts: list[tuple[PromptVersion, Prompt]], sample: int = 50) -> None:
        """Reject a run up front when a prompt's {{variables}} can't be filled from any of the first records.

        Without this, every item would fail at execution time with "Missing variables".
        """
        if not prompts:
            return
        records = [r for r in (await DatasetService(self.db).records(dversion))[:sample] if r.is_valid]
        if not records:
            return
        available = [record_variables(r) for r in records]
        for pv, prompt in prompts:
            missing: list[str] = []
            for values in available:
                try:
                    render_messages(pv.messages, values)
                    missing = []
                    break  # at least one record renders: fine (others fail individually and are reported per item)
                except MissingVariablesError as exc:
                    missing = exc.missing
            if missing:
                keys = sorted(available[0])
                raise ValidationAppError(
                    f"Prompt '{prompt.name}' v{pv.version_number} needs {', '.join('{{' + m + '}}' for m in missing)}, "
                    f"which these records don't provide. Records provide: {', '.join(keys)}.",
                    code="prompt_variables_unmatched",
                    details={"prompt": prompt.name, "version": pv.version_number, "missing": missing, "available": keys},
                )

    async def create(self, project_id: uuid.UUID, actor: uuid.UUID | None, body: EvaluationCreate) -> EvaluationRun:
        if body.experiment_id is not None:
            exp = await self.db.get(Experiment, body.experiment_id)
            if exp is None or exp.project_id != project_id:
                raise ValidationAppError("Experiment not found")
        if body.baseline_run_id is not None:
            await self.get(project_id, body.baseline_run_id)
        config, dversion, simulated = await self.build_configuration(project_id, body)
        run = EvaluationRun(
            project_id=project_id, experiment_id=body.experiment_id, name=body.name, dataset_version_id=dversion.id,
            prompt_version_id=body.prompt_version_ids[0] if body.prompt_version_ids else None, configuration=config,
            is_simulated=simulated, baseline_run_id=body.baseline_run_id, created_by=actor,
            total_items=min(dversion.valid_count, body.max_records or dversion.valid_count) * len(config["variants"]),
        )
        self.db.add(run)
        await self.db.flush()
        return run

    async def enqueue(self, run: EvaluationRun) -> None:
        job_id = await get_queue().enqueue("evaluation.run", {"run_id": str(run.id)}, run.project_id)
        run.job_id = job_id

    async def cancel(self, run: EvaluationRun) -> EvaluationRun:
        if run.status in (EvalStatus.COMPLETED, EvalStatus.FAILED, EvalStatus.CANCELLED):
            raise ValidationAppError(f"Run already {run.status}")
        run.cancel_requested = True
        if run.status == EvalStatus.QUEUED:
            run.status = EvalStatus.CANCELLED
            run.completed_at = utcnow()
        return run

    async def retry_failed(self, run: EvaluationRun) -> int:
        if run.status in (EvalStatus.QUEUED, EvalStatus.RUNNING):
            raise ValidationAppError("Run is still in progress")
        res = await self.db.execute(
            delete(EvaluationResult).where(EvaluationResult.evaluation_run_id == run.id, EvaluationResult.status == "failed")
        )
        n = res.rowcount or 0
        completed = await self.db.scalar(select(func.count(EvaluationResult.id)).where(EvaluationResult.evaluation_run_id == run.id)) or 0
        await self.db.execute(
            update(EvaluationRun).where(EvaluationRun.id == run.id).values(
                status=EvalStatus.QUEUED, failed_items=0, completed_items=completed, cancel_requested=False, completed_at=None, error=None
            )
        )
        return n


async def to_out(db: AsyncSession, run: EvaluationRun) -> EvaluationOut:
    cfg = run.configuration or {}
    ds = cfg.get("dataset") or {}
    email = None
    if run.created_by:
        u = await db.get(User, run.created_by)
        email = u.email if u else None
    return EvaluationOut(
        id=run.id, name=run.name, status=run.status, experiment_id=run.experiment_id,
        dataset_id=uuid.UUID(ds["dataset_id"]) if ds.get("dataset_id") else None, dataset_name=ds.get("name"),
        dataset_version=ds.get("version_number"), prompt_version_id=run.prompt_version_id,
        variants=[{k: v.get(k) for k in ("key", "label", "provider", "model", "connection_name", "prompt_name", "prompt_version_number", "prompt_version_id")} for v in cfg.get("variants", [])],
        metrics=[{k: m.get(k) for k in ("name", "family", "version", "threshold", "weight")} for m in cfg.get("metrics", [])],
        total_items=run.total_items, completed_items=run.completed_items, failed_items=run.failed_items, is_simulated=run.is_simulated,
        baseline_run_id=run.baseline_run_id, regressed=(run.regression or {}).get("regressed") if run.regression else None,
        headline=headline(run.summary), created_by_email=email, created_at=run.created_at, started_at=run.started_at,
        completed_at=run.completed_at, error=run.error,
    )
