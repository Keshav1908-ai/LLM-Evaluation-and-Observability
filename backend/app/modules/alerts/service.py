from __future__ import annotations

import logging
import operator as op
import uuid
from datetime import timedelta
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_sessionmaker, utcnow
from app.models import AlertEvent, AlertMetric, AlertRule, EvaluationRun, Project, ProviderConnection
from app.modules.alerts.channels import channels_for
from app.modules.analytics.service import AnalyticsService, Scope

logger = logging.getLogger("llminsight.alerts")

OPERATORS = {"gt": op.gt, "gte": op.ge, "lt": op.lt, "lte": op.le}
SYMBOL = {"gt": ">", "gte": "≥", "lt": "<", "lte": "≤"}
UNITS = {
    AlertMetric.LATENCY_P95: "ms", AlertMetric.LATENCY_AVG: "ms", AlertMetric.ERROR_RATE: "", AlertMetric.COST: "USD (est.)",
    AlertMetric.TOKENS: "tokens", AlertMetric.EVAL_SCORE: "", AlertMetric.PROVIDER_AVAILABILITY: "", AlertMetric.REGRESSION: "",
}
RUN_METRICS = {AlertMetric.EVAL_SCORE, AlertMetric.REGRESSION}


def breached(rule: AlertRule, value: float | None) -> bool:
    return value is not None and OPERATORS[rule.operator](value, rule.threshold)


class AlertService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db

    async def observe(self, rule: AlertRule) -> tuple[float | None, dict[str, Any]]:
        cfg = rule.configuration or {}
        now = utcnow()
        scope = Scope(
            project_id=rule.project_id, start=now - timedelta(minutes=rule.window_minutes), end=now,
            environments=[cfg["environment"]] if cfg.get("environment") else [],
            models=[cfg["model"]] if cfg.get("model") else [],
        )
        if rule.metric in (AlertMetric.LATENCY_P95, AlertMetric.LATENCY_AVG, AlertMetric.ERROR_RATE, AlertMetric.COST, AlertMetric.TOKENS):
            totals = await AnalyticsService(self.db).totals(scope)
            if totals["requests"] < int(cfg.get("min_requests", 1 if rule.metric in (AlertMetric.COST, AlertMetric.TOKENS) else 5)):
                return None, {"reason": "insufficient traffic", "requests": totals["requests"]}
            value = {
                AlertMetric.LATENCY_P95: totals["latency_p95_ms"], AlertMetric.LATENCY_AVG: totals["avg_latency_ms"],
                AlertMetric.ERROR_RATE: totals["error_rate"], AlertMetric.COST: totals["estimated_cost"], AlertMetric.TOKENS: totals["total_tokens"],
            }[AlertMetric(rule.metric)]
            return (float(value) if value is not None else None), {"requests": totals["requests"], "window_minutes": rule.window_minutes}
        if rule.metric == AlertMetric.PROVIDER_AVAILABILITY:
            conn_id = cfg.get("provider_connection_id")
            if not conn_id:
                return None, {"reason": "no provider configured"}
            conn = await self.db.get(ProviderConnection, uuid.UUID(conn_id))
            if conn is None or conn.project_id != rule.project_id:
                return None, {"reason": "provider not found"}
            from app.modules.providers.service import ProviderService

            ok, latency, message, _ = await ProviderService(self.db).test(conn)
            return (1.0 if ok else 0.0), {"provider": conn.name, "message": message, "latency_ms": latency}
        return None, {"reason": "evaluated on run completion"}

    async def fire(self, rule: AlertRule, value: float | None, context: dict[str, Any], message: str | None = None) -> AlertEvent | None:
        now = utcnow()
        recent = await self.db.scalar(
            select(AlertEvent)
            .where(AlertEvent.alert_rule_id == rule.id, AlertEvent.status != "resolved")
            .order_by(AlertEvent.triggered_at.desc())
            .limit(1)
        )
        if recent is not None and recent.triggered_at > now - timedelta(minutes=rule.cooldown_minutes):
            return None  # still open and within cooldown: do not spam
        unit = UNITS.get(AlertMetric(rule.metric), "")
        shown = f"{value:.4g}" if value is not None else "n/a"
        event = AlertEvent(
            alert_rule_id=rule.id, project_id=rule.project_id, triggered_at=now, observed_value=value, threshold=rule.threshold,
            severity=rule.severity, status="open",
            message=message or f"{rule.metric} = {shown} {unit} {SYMBOL[rule.operator]} threshold {rule.threshold:g} {unit}".strip(),
            context=context,
        )
        self.db.add(event)
        await self.db.flush()
        project = await self.db.get(Project, rule.project_id)
        deliveries = []
        if project is not None:
            for ch in channels_for(project, rule):
                deliveries.append(await ch.deliver(self.db, project, rule, event))
        event.context = {**context, "deliveries": deliveries}
        return event

    async def evaluate_rule(self, rule: AlertRule, *, dry_run: bool = False) -> AlertEvent | None:
        if rule.metric in RUN_METRICS:
            return None
        value, context = await self.observe(rule)
        rule.last_evaluated_at = utcnow()
        rule.last_observed_value = value
        if dry_run or not breached(rule, value):
            if not dry_run and value is not None and (rule.configuration or {}).get("auto_resolve", True):
                await self._auto_resolve(rule)
            return None
        return await self.fire(rule, value, context)

    async def _auto_resolve(self, rule: AlertRule) -> None:
        for ev in (await self.db.scalars(select(AlertEvent).where(AlertEvent.alert_rule_id == rule.id, AlertEvent.status != "resolved"))).all():
            ev.status = "resolved"
            ev.resolved_at = utcnow()
            ev.context = {**(ev.context or {}), "auto_resolved": True}


async def evaluate_run_rules(run_id: uuid.UUID) -> int:
    """Evaluate eval_score / regression rules after an evaluation run completes."""
    fired = 0
    async with get_sessionmaker()() as db:
        run = await db.get(EvaluationRun, run_id)
        if run is None:
            return 0
        rules = (
            await db.scalars(
                select(AlertRule).where(AlertRule.project_id == run.project_id, AlertRule.enabled.is_(True), AlertRule.metric.in_([m.value for m in RUN_METRICS]))
            )
        ).all()
        svc = AlertService(db)
        for rule in rules:
            cfg = rule.configuration or {}
            if cfg.get("experiment_id") and str(run.experiment_id) != cfg["experiment_id"]:
                continue
            ctx = {"run_id": str(run.id), "run_name": run.name, "is_simulated": run.is_simulated}
            if rule.metric == AlertMetric.EVAL_SCORE:
                metric = cfg.get("metric_name")
                means = [
                    m["mean"]
                    for v in ((run.summary or {}).get("variants") or {}).values()
                    for name, m in v.get("metrics", {}).items()
                    if (metric is None or name == metric) and m.get("mean") is not None
                ]
                if not means:
                    continue
                value = min(means)  # worst variant
                rule.last_observed_value = value
                rule.last_evaluated_at = utcnow()
                if breached(rule, value):
                    msg = f"Evaluation '{run.name}': {metric or 'score'} = {value:.3f} {SYMBOL[rule.operator]} {rule.threshold:g}"
                    if await svc.fire(rule, value, {**ctx, "metric": metric}, msg):
                        fired += 1
            elif rule.metric == AlertMetric.REGRESSION and run.regression:
                comps = [c for c in run.regression.get("comparisons", []) if not cfg.get("metric_name") or c["metric"] == cfg["metric_name"]]
                worst = min((c["delta"] for c in comps), default=None)
                rule.last_observed_value = worst
                rule.last_evaluated_at = utcnow()
                regressed = [c for c in comps if c["regressed"]]
                if regressed:
                    names = ", ".join(sorted({c["metric"] for c in regressed}))
                    msg = f"Regression in '{run.name}' vs baseline '{run.regression.get('baseline_name')}': {names} (worst Δ {worst:+.3f})"
                    if await svc.fire(rule, worst, {**ctx, "regressed": regressed[:10]}, msg):
                        fired += 1
        await db.commit()
    return fired
