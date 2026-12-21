"""Evaluation run executor.

Executes items = valid dataset records × variants with bounded concurrency. Each item is committed on its
own, so a crash preserves partial results; re-running skips items that already have a result (resume).
Cancellation is cooperative and checked before each item.
"""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.core.database import get_sessionmaker, utcnow
from app.core.telemetry import EVAL_ITEMS
from app.evaluation.judge import judge_evaluate
from app.evaluation.registry import REGISTRY, EvalContext, run_evaluator
from app.evaluation.summary import compare_to_baseline, summarize
from app.integrations.providers.base import ProviderAdapter, ProviderError
from app.models import DatasetRecord, EvalStatus, EvaluationResult, EvaluationRun, PromptVersion, ProviderConnection
from app.modules.prompts.service import build_request
from app.modules.prompts.templating import MissingVariablesError, render_messages
from app.modules.providers.pricing import PricingResolver, estimate_cost
from app.modules.providers.service import ProviderService

logger = logging.getLogger("llminsight.evaluation.engine")

JUDGE_METRIC = "llm_judge"


def record_input_text(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, dict):
        for key in ("question", "query", "input", "prompt", "text"):
            if isinstance(value.get(key), str):
                return value[key]
    return json.dumps(value, ensure_ascii=False)


def record_variables(record: DatasetRecord) -> dict[str, Any]:
    base: dict[str, Any] = dict(record.input) if isinstance(record.input, dict) else {}
    base.setdefault("input", record_input_text(record.input))
    base.setdefault("question", record_input_text(record.input))
    contexts = record.reference_context or []
    base.setdefault("context", "\n\n".join(contexts))
    base.setdefault("reference_context", contexts)
    base.setdefault("metadata", record.metadata_ or {})
    return base


class RunExecutor:
    def __init__(self, run_id: uuid.UUID) -> None:
        self.run_id = run_id
        self.sm = get_sessionmaker()
        self.adapters: dict[str, ProviderAdapter] = {}
        self.judge_adapter: ProviderAdapter | None = None
        self.versions: dict[str, PromptVersion] = {}

    async def _prepare(self) -> tuple[EvaluationRun, list[DatasetRecord], PricingResolver] | None:
        async with self.sm() as db:
            run = await db.get(EvaluationRun, self.run_id)
            if run is None or run.status in (EvalStatus.COMPLETED, EvalStatus.CANCELLED):
                return None
            if run.cancel_requested:
                run.status = EvalStatus.CANCELLED
                run.completed_at = utcnow()
                await db.commit()
                return None
            run.status = EvalStatus.RUNNING
            run.started_at = run.started_at or utcnow()
            run.error = None
            cfg = run.configuration
            psvc = ProviderService(db)
            for v in cfg["variants"]:
                conn = await db.get(ProviderConnection, uuid.UUID(v["provider_connection_id"]))
                if conn is None or conn.project_id != run.project_id:
                    raise RuntimeError(f"Provider connection for variant {v['key']} no longer exists")
                self.adapters[v["key"]] = psvc.adapter_for(conn)
                if v.get("prompt_version_id"):
                    pv = await db.get(PromptVersion, uuid.UUID(v["prompt_version_id"]))
                    if pv is None:
                        raise RuntimeError("Prompt version referenced by the run no longer exists")
                    self.versions[v["key"]] = pv
            judge = cfg.get("judge") or {}
            if judge.get("provider_connection_id"):
                jconn = await db.get(ProviderConnection, uuid.UUID(judge["provider_connection_id"]))
                if jconn is not None and jconn.project_id == run.project_id:
                    self.judge_adapter = psvc.adapter_for(jconn)
            records = list(
                (
                    await db.scalars(
                        select(DatasetRecord)
                        .where(DatasetRecord.dataset_version_id == run.dataset_version_id, DatasetRecord.is_valid.is_(True))
                        .order_by(DatasetRecord.index)
                    )
                ).all()
            )
            if cfg.get("max_records"):
                records = records[: int(cfg["max_records"])]
            run.total_items = len(records) * len(cfg["variants"])
            pricing = await PricingResolver.load(db, run.project_id)
            await db.commit()
            return run, records, pricing

    async def run(self) -> dict[str, Any]:
        try:
            prepared = await self._prepare()
        except Exception as exc:
            await self._fail(str(exc))
            raise
        if prepared is None:
            return {"skipped": True}
        run, records, pricing = prepared
        cfg = run.configuration

        async with self.sm() as db:
            done = {
                (rid, key)
                for rid, key in (
                    await db.execute(
                        select(EvaluationResult.dataset_record_id, EvaluationResult.variant_key).where(EvaluationResult.evaluation_run_id == run.id)
                    )
                ).all()
            }
        items = [(rec, v) for rec in records for v in cfg["variants"] if (rec.id, v["key"]) not in done]
        sem = asyncio.Semaphore(max(1, min(16, int(cfg.get("concurrency", 4)))))
        cancelled = asyncio.Event()

        async def worker(rec: DatasetRecord, variant: dict[str, Any]) -> None:
            async with sem:
                if cancelled.is_set():
                    return
                if await self._cancel_requested():
                    cancelled.set()
                    return
                await self._execute_item(run, rec, variant, pricing)

        await asyncio.gather(*(worker(r, v) for r, v in items))
        return await self._finalize(cancelled.is_set())

    async def _cancel_requested(self) -> bool:
        async with self.sm() as db:
            return bool(await db.scalar(select(EvaluationRun.cancel_requested).where(EvaluationRun.id == self.run_id)))

    async def _execute_item(self, run: EvaluationRun, record: DatasetRecord, variant: dict[str, Any], pricing: PricingResolver) -> None:
        cfg = run.configuration
        adapter = self.adapters[variant["key"]]
        version = self.versions.get(variant["key"])
        gen_cfg = dict(variant.get("generation") or {})
        error: dict[str, Any] | None = None
        output: str | None = None
        latency = ttft = in_tok = out_tok = None
        cost: Decimal | None = None
        started = datetime.now(UTC)
        messages: list[dict[str, str]] = []
        try:
            if version is not None:
                messages = render_messages(version.messages, record_variables(record))
            else:
                messages = [{"role": "user", "content": record_input_text(record.input)}]
            result = await adapter.generate(build_request(messages, gen_cfg, variant["model"]))
            output = result.text
            latency, ttft = result.latency_ms, result.time_to_first_token_ms
            in_tok, out_tok = result.usage.input_tokens, result.usage.output_tokens
            cost = estimate_cost(in_tok, out_tok, pricing.quote(variant["model"], started, variant.get("provider")))
        except MissingVariablesError as exc:
            error = {"category": "template", "message": str(exc), "missing": exc.missing}
        except ProviderError as exc:
            error = exc.to_dict()
        except Exception as exc:  # noqa: BLE001
            logger.exception("evaluation item failed")
            error = {"category": "internal", "message": f"{exc.__class__.__name__}: {exc}"}

        metric_results: dict[str, Any] = {}
        weighted = None
        if error is None and output is not None:
            ctx = EvalContext(
                input_text=record_input_text(record.input), output=output, expected_output=record.expected_output,
                reference_answer=record.reference_answer, contexts=list(record.reference_context or []),
                record_metadata=dict(record.metadata_ or {}), labels=dict(record.labels or {}), latency_ms=latency,
                input_tokens=in_tok, output_tokens=out_tok,
            )
            for m in cfg["metrics"]:
                if m["name"] == JUDGE_METRIC:
                    judge = cfg.get("judge") or {}
                    outcome = await judge_evaluate(ctx, {**m.get("params", {}), "criteria": judge.get("criteria")}, self.judge_adapter, judge.get("model"))
                    version_str = "judge-1.0.0"
                else:
                    spec = REGISTRY[m["name"]]
                    outcome = await run_evaluator(spec, ctx, m.get("params") or {})
                    version_str = spec.version
                thr = m.get("threshold")
                metric_results[m["name"]] = {
                    "score": outcome.score,
                    "passed": (outcome.score >= thr) if (outcome.score is not None and thr is not None) else None,
                    "explanation": outcome.explanation,
                    "details": outcome.details,
                    "skipped": outcome.skipped,
                    "evaluator_version": version_str,
                }
            weights = {m["name"]: float(m["weight"]) for m in cfg["metrics"] if m.get("weight")}
            if weights:
                scored = [(metric_results[n]["score"], w) for n, w in weights.items() if metric_results.get(n, {}).get("score") is not None]
                if scored:
                    weighted = sum(s * w for s, w in scored) / sum(w for _, w in scored)

        status = "failed" if error else "completed"
        async with self.sm() as db:
            db.add(
                EvaluationResult(
                    evaluation_run_id=run.id, dataset_record_id=record.id, variant_key=variant["key"],
                    prompt_version_id=uuid.UUID(variant["prompt_version_id"]) if variant.get("prompt_version_id") else None,
                    provider=variant.get("provider", ""), model_identifier=variant["model"], rendered_messages=messages,
                    actual_output=output, metric_results=metric_results, weighted_score=weighted, execution_latency_ms=latency,
                    time_to_first_token_ms=ttft, input_tokens=in_tok, output_tokens=out_tok, estimated_cost=cost,
                    status=status, error_details=error,
                )
            )
            counter = EvaluationRun.failed_items if error else EvaluationRun.completed_items
            await db.execute(update(EvaluationRun).where(EvaluationRun.id == run.id).values({counter: counter + 1}))
            try:
                await db.commit()
            except IntegrityError:  # duplicate item from a concurrent retry: idempotent no-op
                await db.rollback()
                return
        EVAL_ITEMS.labels(status).inc()

    async def _finalize(self, cancelled: bool) -> dict[str, Any]:
        async with self.sm() as db:
            run = await db.get(EvaluationRun, self.run_id)
            assert run is not None
            summary = await build_summary(db, run)
            run.summary = summary
            if cancelled or run.cancel_requested:
                run.status = EvalStatus.CANCELLED
            elif run.total_items and run.failed_items == run.total_items:
                run.status = EvalStatus.FAILED
                run.error = "All items failed; see record-level errors"
            else:
                run.status = EvalStatus.COMPLETED
            run.completed_at = utcnow()
            if run.status == EvalStatus.COMPLETED and run.baseline_run_id:
                baseline = await db.get(EvaluationRun, run.baseline_run_id)
                if baseline is not None and baseline.summary:
                    reg_cfg = run.configuration.get("regression") or {}
                    run.regression = {
                        "baseline_run_id": str(baseline.id),
                        "baseline_name": baseline.name,
                        **compare_to_baseline(
                            summary, baseline.summary, absolute=float(reg_cfg.get("absolute", 0.05)),
                            percentage=float(reg_cfg.get("percentage", 10.0)), metrics=reg_cfg.get("metrics"),
                            record_deltas=await record_regressions(db, run, baseline),
                        ),
                    }
            await db.commit()
            status = run.status
        if status == EvalStatus.COMPLETED:
            from app.modules.alerts.service import evaluate_run_rules

            await evaluate_run_rules(self.run_id)
        from app.modules.notifications.service import notify_run_finished

        await notify_run_finished(self.run_id)
        return {"status": status}

    async def _fail(self, message: str) -> None:
        async with self.sm() as db:
            run = await db.get(EvaluationRun, self.run_id)
            if run is not None:
                run.status = EvalStatus.FAILED
                run.error = message[:4000]
                run.completed_at = utcnow()
                await db.commit()


async def build_summary(db, run: EvaluationRun) -> dict[str, Any]:  # type: ignore[no-untyped-def]
    rows = (
        await db.execute(
            select(
                EvaluationResult.variant_key, EvaluationResult.status, EvaluationResult.metric_results,
                EvaluationResult.execution_latency_ms, EvaluationResult.time_to_first_token_ms, EvaluationResult.input_tokens,
                EvaluationResult.output_tokens, EvaluationResult.estimated_cost, EvaluationResult.weighted_score,
                EvaluationResult.model_identifier, EvaluationResult.provider, EvaluationResult.prompt_version_id,
            ).where(EvaluationResult.evaluation_run_id == run.id)
        )
    ).all()
    results = [
        {
            "variant_key": r[0], "status": r[1], "metric_results": r[2] or {}, "latency": r[3], "ttft": r[4], "in_tok": r[5],
            "out_tok": r[6], "cost": float(r[7]) if r[7] is not None else None, "weighted": float(r[8]) if r[8] is not None else None,
            "model": r[9], "provider": r[10], "prompt_version_id": str(r[11]) if r[11] else None,
        }
        for r in rows
    ]
    summary = summarize(results, run.configuration.get("metrics", []))
    labels = {v["key"]: v.get("label") for v in run.configuration.get("variants", [])}
    for key, v in summary["variants"].items():
        v["label"] = labels.get(key) or key
    return summary


async def record_regressions(db, run: EvaluationRun, baseline: EvaluationRun, limit: int = 25) -> dict[str, list[dict[str, Any]]]:  # type: ignore[no-untyped-def]
    """Per metric: records whose score dropped the most vs. the baseline (matched by record_key)."""

    async def scores(r: EvaluationRun) -> dict[str, dict[str, float]]:
        rows = (
            await db.execute(
                select(DatasetRecord.record_key, EvaluationResult.metric_results, EvaluationResult.model_identifier)
                .join(DatasetRecord, DatasetRecord.id == EvaluationResult.dataset_record_id)
                .where(EvaluationResult.evaluation_run_id == r.id, EvaluationResult.status == "completed")
            )
        ).all()
        out: dict[str, dict[str, float]] = {}
        for key, mr, model in rows:
            for metric, res in (mr or {}).items():
                if res.get("score") is not None:
                    out.setdefault(metric, {})[f"{key}|{model}"] = float(res["score"])
        return out

    cur, base = await scores(run), await scores(baseline)
    out: dict[str, list[dict[str, Any]]] = {}
    for metric, cur_scores in cur.items():
        base_scores = base.get(metric, {})
        if not base_scores:
            continue
        # Fall back to matching on record key only if models differ between runs.
        base_by_record = {k.split("|")[0]: v for k, v in base_scores.items()}
        drops = []
        for k, v in cur_scores.items():
            record_key = k.split("|")[0]
            b = base_scores.get(k, base_by_record.get(record_key))
            if b is not None and v < b:
                drops.append({"record_key": record_key, "model": k.split("|")[1], "baseline": b, "current": v, "delta": round(v - b, 4)})
        drops.sort(key=lambda d: d["delta"])
        if drops:
            out[metric] = drops[:limit]
    return out
