"""Analytics queries over traces/spans. SQL does the grouping; percentiles use percentile_cont on PostgreSQL
and an exact linear-interpolated computation in Python on SQLite (same definition)."""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import Select, and_, case, func, literal_column, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.evaluation.summary import percentile
from app.models import AlertEvent, EvaluationRun, Prompt, PromptVersion, Span, Trace

GRAN_STEP = {"minute": timedelta(minutes=1), "hour": timedelta(hours=1), "day": timedelta(days=1)}
_SQLITE_FMT = {"minute": "%Y-%m-%dT%H:%M:00", "hour": "%Y-%m-%dT%H:00:00", "day": "%Y-%m-%dT00:00:00"}


@dataclass
class Scope:
    project_id: uuid.UUID
    start: datetime
    end: datetime
    environments: list[str] = field(default_factory=list)
    models: list[str] = field(default_factory=list)
    providers: list[str] = field(default_factory=list)


def floor_bucket(dt: datetime, gran: str) -> datetime:
    if gran == "minute":
        return dt.replace(second=0, microsecond=0)
    if gran == "hour":
        return dt.replace(minute=0, second=0, microsecond=0)
    return dt.replace(hour=0, minute=0, second=0, microsecond=0)


def bucket_keys(start: datetime, end: datetime, gran: str) -> list[str]:
    cur = floor_bucket(start, gran)
    keys = []
    while cur <= end and len(keys) < 2000:
        keys.append(cur.strftime("%Y-%m-%dT%H:%M:%S"))
        cur += GRAN_STEP[gran]
    return keys


class AnalyticsService:
    def __init__(self, db: AsyncSession) -> None:
        self.db = db
        self.dialect = db.bind.dialect.name if db.bind is not None else "sqlite"

    @property
    def is_pg(self) -> bool:
        return self.dialect == "postgresql"

    def bucket(self, col: Any, gran: str) -> Any:
        if self.is_pg:
            return func.to_char(func.date_trunc(gran, func.timezone("UTC", col)), 'YYYY-MM-DD"T"HH24:MI:SS')
        return func.strftime(_SQLITE_FMT[gran], col)

    def _trace_scope(self, q: Select[Any], s: Scope) -> Select[Any]:
        q = q.where(Trace.project_id == s.project_id, Trace.start_time >= s.start, Trace.start_time <= s.end)
        if s.environments:
            q = q.where(Trace.environment.in_(s.environments))
        if s.models:
            q = q.where(Trace.primary_model.in_(s.models))
        if s.providers:
            q = q.where(Trace.primary_provider.in_(s.providers))
        return q

    def _span_scope(self, q: Select[Any], s: Scope) -> Select[Any]:
        q = q.where(Span.project_id == s.project_id, Span.start_time >= s.start, Span.start_time <= s.end)
        if s.models:
            q = q.where(Span.model_identifier.in_(s.models))
        if s.providers:
            q = q.where(Span.provider.in_(s.providers))
        if s.environments:
            q = q.join(Trace, Trace.id == Span.trace_id).where(Trace.environment.in_(s.environments))
        return q

    async def _percentiles(self, s: Scope, ps: tuple[float, ...] = (0.5, 0.9, 0.95, 0.99)) -> dict[str, float | None]:
        if self.is_pg:
            cols = [func.percentile_cont(p).within_group(Trace.duration_ms.asc()) for p in ps]
            row = (await self.db.execute(self._trace_scope(select(*cols), s).where(Trace.duration_ms.is_not(None)))).one()
            return {f"p{int(p * 100)}": (round(float(v), 1) if v is not None else None) for p, v in zip(ps, row, strict=True)}
        vals = [float(v) for v in (await self.db.scalars(self._trace_scope(select(Trace.duration_ms), s).where(Trace.duration_ms.is_not(None)))).all()]
        return {f"p{int(p * 100)}": (round(percentile(vals, p), 1) if vals else None) for p in ps}  # type: ignore[arg-type]

    # ------------------------------------------------------------------ overview

    async def totals(self, s: Scope) -> dict[str, Any]:
        """Window totals in a single scan: counts, tokens, cost, sessions, demo share and latency percentiles."""
        ps = (0.5, 0.9, 0.95, 0.99)
        if self.is_pg:
            q = self._trace_scope(
                select(
                    func.count(Trace.id),
                    func.sum(case((Trace.status == "error", 1), else_=0)),
                    func.avg(Trace.duration_ms),
                    func.sum(Trace.input_tokens),
                    func.sum(Trace.output_tokens),
                    func.sum(Trace.estimated_cost),
                    func.count(func.distinct(Trace.session_id)),
                    func.sum(case((Trace.is_demo.is_(True), 1), else_=0)),
                    *[func.percentile_cont(p).within_group(Trace.duration_ms.asc()) for p in ps],
                ),
                s,
            )
            total, errors, avg_lat, tin, tout, cost, sessions, demo, *pcts = (await self.db.execute(q)).one()
            pct_vals = [round(float(v), 1) if v is not None else None for v in pcts]
        else:
            # SQLite: one pass over the window's rows; aggregates and exact percentiles computed in Python.
            rows = (await self.db.execute(self._trace_scope(
                select(Trace.status, Trace.duration_ms, Trace.input_tokens, Trace.output_tokens, Trace.estimated_cost, Trace.session_id, Trace.is_demo), s,
            ))).all()
            total = len(rows)
            errors = sum(1 for r in rows if r[0] == "error")
            durations = sorted(float(r[1]) for r in rows if r[1] is not None)
            avg_lat = sum(durations) / len(durations) if durations else None
            tin = sum(r[2] or 0 for r in rows)
            tout = sum(r[3] or 0 for r in rows)
            cost = sum(float(r[4] or 0) for r in rows)
            sessions = len({r[5] for r in rows if r[5] is not None})
            demo = sum(1 for r in rows if r[6])
            pct_vals = [round(percentile(durations, p, presorted=True), 1) if durations else None for p in ps]  # type: ignore[arg-type]
        total = total or 0
        errors = errors or 0
        return {
            "requests": total,
            "successful": total - errors,
            "failed": errors,
            "error_rate": round(errors / total, 4) if total else 0.0,
            "avg_latency_ms": round(float(avg_lat), 1) if avg_lat is not None else None,
            **{f"latency_p{int(p * 100)}_ms": v for p, v in zip(ps, pct_vals, strict=True)},
            "input_tokens": int(tin or 0),
            "output_tokens": int(tout or 0),
            "total_tokens": int((tin or 0) + (tout or 0)),
            "estimated_cost": round(float(cost or 0), 6),
            "sessions": sessions or 0,
            "demo_traces": int(demo or 0),
        }

    async def quality_pass_rate(self, s: Scope) -> dict[str, Any]:
        runs = (
            await self.db.scalars(
                select(EvaluationRun).where(
                    EvaluationRun.project_id == s.project_id, EvaluationRun.status == "completed",
                    EvaluationRun.completed_at >= s.start, EvaluationRun.completed_at <= s.end,
                )
            )
        ).all()
        passed = checks = 0
        simulated = False
        for r in runs:
            simulated = simulated or r.is_simulated
            for v in ((r.summary or {}).get("variants") or {}).values():
                for m in v.get("metrics", {}).values():
                    if m.get("pass_rate") is not None and m.get("n"):
                        passed += m["pass_rate"] * m["n"]
                        checks += m["n"]
        return {
            "eval_pass_rate": round(passed / checks, 4) if checks else None,
            "eval_checks": checks,
            "eval_runs": len(runs),
            "eval_includes_simulated": simulated,
            "definition": "Share of metric checks meeting their configured threshold across completed runs (unweighted).",
        }

    async def overview(self, s: Scope) -> dict[str, Any]:
        current = await self.totals(s)
        prev_scope = Scope(s.project_id, s.start - (s.end - s.start), s.start, s.environments, s.models, s.providers)
        previous = await self.totals(prev_scope)

        def delta(key: str) -> float | None:
            a, b = current.get(key), previous.get(key)
            if a is None or not b:
                return None
            return round((a - b) / b * 100, 1)

        open_alerts = await self.db.scalar(
            select(func.count(AlertEvent.id)).where(AlertEvent.project_id == s.project_id, AlertEvent.status != "resolved")
        )
        return {
            **current,
            **await self.quality_pass_rate(s),
            "open_alerts": open_alerts or 0,
            "deltas": {k: delta(k) for k in ("requests", "error_rate", "avg_latency_ms", "latency_p95_ms", "total_tokens", "estimated_cost")},
            "cost_is_estimate": True,
        }

    # ------------------------------------------------------------------ time series

    async def request_series(self, s: Scope, gran: str) -> list[dict[str, Any]]:
        b = self.bucket(Trace.start_time, gran).label("b")
        q = self._trace_scope(
            select(b, func.count(Trace.id), func.sum(case((Trace.status == "error", 1), else_=0)), func.avg(Trace.duration_ms),
                   func.sum(Trace.input_tokens), func.sum(Trace.output_tokens), func.sum(Trace.estimated_cost)),
            s,
        ).group_by(literal_column("b"))
        data = {row[0]: row for row in (await self.db.execute(q)).all()}
        minutes = GRAN_STEP[gran].total_seconds() / 60
        out = []
        for key in bucket_keys(s.start, s.end, gran):
            row = data.get(key)
            n = row[1] if row else 0
            err = (row[2] or 0) if row else 0
            out.append({
                "bucket": key, "requests": n, "errors": err, "error_rate": round(err / n, 4) if n else 0.0,
                "avg_latency_ms": round(float(row[3]), 1) if row and row[3] is not None else None,
                "input_tokens": int(row[4] or 0) if row else 0, "output_tokens": int(row[5] or 0) if row else 0,
                "cost": round(float(row[6] or 0), 6) if row else 0.0, "rpm": round(n / minutes, 3),
            })
        return out

    async def latency_series(self, s: Scope, gran: str) -> list[dict[str, Any]]:
        b = self.bucket(Trace.start_time, gran).label("b")
        if self.is_pg:
            cols = [func.percentile_cont(p).within_group(Trace.duration_ms.asc()) for p in (0.5, 0.9, 0.95, 0.99)]
            q = self._trace_scope(select(b, *cols), s).where(Trace.duration_ms.is_not(None)).group_by(literal_column("b"))
            data = {r[0]: [float(x) if x is not None else None for x in r[1:]] for r in (await self.db.execute(q)).all()}
        else:
            q = self._trace_scope(select(b, Trace.duration_ms), s).where(Trace.duration_ms.is_not(None))
            grouped: dict[str, list[float]] = defaultdict(list)
            for key, d in (await self.db.execute(q)).all():
                grouped[key].append(float(d))
            data = {k: [percentile(v, p) for p in (0.5, 0.9, 0.95, 0.99)] for k, v in grouped.items()}
        out = []
        for key in bucket_keys(s.start, s.end, gran):
            vals = data.get(key)
            out.append({"bucket": key, **{f"p{p}": (round(v, 1) if vals and v is not None else None) for p, v in zip((50, 90, 95, 99), vals or [None] * 4, strict=True)}})
        return out

    async def latency_histogram(self, s: Scope) -> list[dict[str, Any]]:
        edges = [0, 100, 250, 500, 1000, 2000, 4000, 8000, 16000]
        cases = [(and_(Trace.duration_ms >= lo, Trace.duration_ms < hi), i) for i, (lo, hi) in enumerate(zip(edges, edges[1:], strict=False))]
        idx = case(*cases, else_=len(edges) - 1).label("i")
        q = self._trace_scope(select(idx, func.count(Trace.id)), s).where(Trace.duration_ms.is_not(None)).group_by(literal_column("i"))
        counts = dict((await self.db.execute(q)).all())
        labels = [f"{lo}–{hi} ms" for lo, hi in zip(edges, edges[1:], strict=False)] + [f"≥{edges[-1]} ms"]
        return [{"bucket": labels[i], "count": counts.get(i, 0)} for i in range(len(labels))]

    # ------------------------------------------------------------------ breakdowns

    async def breakdown(self, s: Scope, dimension: str) -> list[dict[str, Any]]:
        """Group LLM usage (spans with a model) or traces by a dimension."""
        if dimension in ("model", "provider"):
            col = Span.model_identifier if dimension == "model" else Span.provider
            q = self._span_scope(
                select(col, func.count(Span.id), func.sum(Span.input_tokens), func.sum(Span.output_tokens), func.sum(Span.estimated_cost),
                       func.sum(case((Span.status == "error", 1), else_=0)), func.avg(Span.duration_ms)),
                s,
            ).where(Span.model_identifier.is_not(None)).group_by(col)
        elif dimension == "environment":
            q = self._trace_scope(
                select(Trace.environment, func.count(Trace.id), func.sum(Trace.input_tokens), func.sum(Trace.output_tokens),
                       func.sum(Trace.estimated_cost), func.sum(case((Trace.status == "error", 1), else_=0)), func.avg(Trace.duration_ms)),
                s,
            ).group_by(Trace.environment)
        elif dimension == "prompt":
            q = self._trace_scope(
                select(Prompt.name, func.count(Trace.id), func.sum(Trace.input_tokens), func.sum(Trace.output_tokens),
                       func.sum(Trace.estimated_cost), func.sum(case((Trace.status == "error", 1), else_=0)), func.avg(Trace.duration_ms))
                .join(PromptVersion, PromptVersion.id == Trace.prompt_version_id)
                .join(Prompt, Prompt.id == PromptVersion.prompt_id),
                s,
            ).group_by(Prompt.name)
        elif dimension == "tag":
            rows = (await self.db.execute(self._trace_scope(select(Trace.tags, Trace.input_tokens, Trace.output_tokens, Trace.estimated_cost, Trace.status, Trace.duration_ms), s))).all()
            agg: dict[str, list[float]] = defaultdict(lambda: [0, 0, 0, 0.0, 0, 0.0])
            for tags, tin, tout, cost, status, dur in rows:
                for t in tags or []:
                    a = agg[t]
                    a[0] += 1
                    a[1] += tin or 0
                    a[2] += tout or 0
                    a[3] += float(cost or 0)
                    a[4] += 1 if status == "error" else 0
                    a[5] += dur or 0
            data = [(k, v[0], v[1], v[2], v[3], v[4], v[5] / v[0] if v[0] else None) for k, v in agg.items()]
            return self._shape(data)
        else:
            raise ValueError(f"Unknown dimension {dimension}")
        return self._shape((await self.db.execute(q)).all())

    @staticmethod
    def _shape(rows: Any) -> list[dict[str, Any]]:
        out = []
        total_cost = sum(float(r[4] or 0) for r in rows) or 0
        total_req = sum(int(r[1] or 0) for r in rows) or 0
        for key, n, tin, tout, cost, err, avg_lat in rows:
            out.append({
                "key": key or "unknown", "requests": int(n or 0), "input_tokens": int(tin or 0), "output_tokens": int(tout or 0),
                "total_tokens": int((tin or 0) + (tout or 0)), "cost": round(float(cost or 0), 6),
                "cost_share": round(float(cost or 0) / total_cost, 4) if total_cost else 0.0,
                "request_share": round(int(n or 0) / total_req, 4) if total_req else 0.0,
                "error_rate": round(int(err or 0) / int(n), 4) if n else 0.0,
                "avg_latency_ms": round(float(avg_lat), 1) if avg_lat is not None else None,
            })
        return sorted(out, key=lambda r: (-r["cost"], -r["requests"]))

    async def models(self, s: Scope) -> list[dict[str, Any]]:
        """Per-model operational health from LLM spans."""
        if self.is_pg:
            return await self._models_pg(s)
        # SQLite: aggregates in SQL; exact percentiles from narrow, pre-sorted value columns (no wide row fetch).
        provider = func.coalesce(Span.provider, "unknown")
        agg = self._span_scope(
            select(provider, Span.model_identifier, func.count(Span.id), func.sum(case((Span.status == "error", 1), else_=0)),
                   func.sum(Span.input_tokens), func.sum(Span.output_tokens), func.sum(Span.estimated_cost), func.sum(Span.duration_ms)),
            s,
        ).where(Span.model_identifier.is_not(None)).group_by(provider, Span.model_identifier)
        lat = await self._sorted_values(s, (provider, Span.model_identifier), Span.duration_ms, Span.model_identifier.is_not(None))
        ttft = await self._sorted_values(s, (provider, Span.model_identifier), Span.time_to_first_token_ms, Span.model_identifier.is_not(None))
        rows = (await self.db.execute(agg)).all()
        total = sum(r[2] for r in rows) or 1
        out = []
        for prov, model, n, errs, tin, tout, cost, dur_sum in rows:
            errs, cost = errs or 0, float(cost or 0)
            gen_seconds = float(dur_sum or 0) / 1000
            key = (prov, model)
            out.append({
                "provider": prov, "model": model, "requests": n, "share": round(n / total, 4),
                "error_rate": round(errs / n, 4),
                "latency_p50_ms": _r(percentile(lat.get(key, []), 0.5, presorted=True)),
                "latency_p95_ms": _r(percentile(lat.get(key, []), 0.95, presorted=True)),
                "ttft_p50_ms": _r(percentile(ttft.get(key, []), 0.5, presorted=True)),
                "input_tokens": int(tin or 0), "output_tokens": int(tout or 0),
                "tokens_per_second": round(int(tout or 0) / gen_seconds, 1) if gen_seconds else None, "cost": round(cost, 6),
                "cost_per_request": round(cost / n, 8) if n else None,
                "health": "degraded" if errs / n > 0.05 else "healthy",
            })
        return sorted(out, key=lambda r: -r["requests"])

    async def _sorted_values(self, s: Scope, keys: tuple[Any, ...], col: Any, *where: Any) -> dict[tuple[Any, ...], list[float]]:
        """{group key: ascending non-null values of col} — one narrow, index-friendly scan for exact percentiles on SQLite."""
        q = self._span_scope(select(*keys, col), s).where(col.is_not(None), *where).order_by(*keys, col)
        out: dict[tuple[Any, ...], list[float]] = defaultdict(list)
        n = len(keys)
        for row in (await self.db.execute(q)).all():
            out[tuple(row[:n])].append(float(row[n]))
        return out

    async def _models_pg(self, s: Scope) -> list[dict[str, Any]]:
        q = self._span_scope(
            select(
                Span.provider, Span.model_identifier, func.count(Span.id),
                func.sum(case((Span.status == "error", 1), else_=0)),
                func.percentile_cont(0.5).within_group(Span.duration_ms.asc()),
                func.percentile_cont(0.95).within_group(Span.duration_ms.asc()),
                func.percentile_cont(0.5).within_group(Span.time_to_first_token_ms.asc()),
                func.sum(Span.input_tokens), func.sum(Span.output_tokens), func.sum(Span.estimated_cost), func.sum(Span.duration_ms),
            ),
            s,
        ).where(Span.model_identifier.is_not(None)).group_by(Span.provider, Span.model_identifier)
        rows = (await self.db.execute(q)).all()
        total = sum(r[2] for r in rows) or 1
        out = []
        for provider, model, n, errs, p50, p95, ttft, tin, tout, cost, dur_sum in rows:
            cost = float(cost or 0)
            gen_seconds = float(dur_sum or 0) / 1000
            out.append({
                "provider": provider or "unknown", "model": model, "requests": n, "share": round(n / total, 4),
                "error_rate": round((errs or 0) / n, 4), "latency_p50_ms": _r(p50), "latency_p95_ms": _r(p95), "ttft_p50_ms": _r(ttft),
                "input_tokens": int(tin or 0), "output_tokens": int(tout or 0),
                "tokens_per_second": round(int(tout or 0) / gen_seconds, 1) if gen_seconds else None, "cost": round(cost, 6),
                "cost_per_request": round(cost / n, 8) if n else None, "health": "degraded" if (errs or 0) / n > 0.05 else "healthy",
            })
        return sorted(out, key=lambda r: -r["requests"])

    async def slow_spans(self, s: Scope, limit: int = 15) -> list[dict[str, Any]]:
        if self.is_pg:
            p95 = func.percentile_cont(0.95).within_group(Span.duration_ms.asc())
            q = self._span_scope(
                select(Span.name, Span.type, func.count(Span.id), func.avg(Span.duration_ms), p95, func.sum(Span.duration_ms),
                       func.sum(Span.estimated_cost), func.sum(case((Span.status == "error", 1), else_=0))),
                s,
            ).where(Span.duration_ms.is_not(None)).group_by(Span.name, Span.type).order_by(p95.desc()).limit(limit)
            return [
                {"name": name, "type": typ, "count": n, "avg_ms": round(float(avg), 1), "p95_ms": _r(p), "total_ms": round(float(tot)),
                 "total_cost": round(float(cost or 0), 6), "error_rate": round((errs or 0) / n, 4)}
                for name, typ, n, avg, p, tot, cost, errs in (await self.db.execute(q)).all()
            ]
        agg = self._span_scope(
            select(Span.name, Span.type, func.count(Span.id), func.avg(Span.duration_ms), func.sum(Span.duration_ms),
                   func.sum(Span.estimated_cost), func.sum(case((Span.status == "error", 1), else_=0))),
            s,
        ).where(Span.duration_ms.is_not(None)).group_by(Span.name, Span.type)
        durs = await self._sorted_values(s, (Span.name, Span.type), Span.duration_ms)
        out = [
            {"name": name, "type": typ, "count": n, "avg_ms": round(float(avg), 1),
             "p95_ms": _r(percentile(durs.get((name, typ), []), 0.95, presorted=True)), "total_ms": round(float(tot)),
             "total_cost": round(float(cost or 0), 6), "error_rate": round((errs or 0) / n, 4)}
            for name, typ, n, avg, tot, cost, errs in (await self.db.execute(agg)).all()
        ]
        return sorted(out, key=lambda r: -(r["p95_ms"] or 0))[:limit]

    async def quality_series(self, s: Scope) -> dict[str, Any]:
        runs = (
            await self.db.scalars(
                select(EvaluationRun)
                .where(EvaluationRun.project_id == s.project_id, EvaluationRun.status == "completed",
                       EvaluationRun.completed_at >= s.start, EvaluationRun.completed_at <= s.end)
                .order_by(EvaluationRun.completed_at)
            )
        ).all()
        points = []
        metrics: set[str] = set()
        regressions = []
        for r in runs:
            agg: dict[str, list[tuple[float, int]]] = defaultdict(list)
            for v in ((r.summary or {}).get("variants") or {}).values():
                for name, m in v.get("metrics", {}).items():
                    if m.get("mean") is not None and m.get("n"):
                        agg[name].append((m["mean"], m["n"]))
            point: dict[str, Any] = {"run_id": str(r.id), "run_name": r.name, "completed_at": r.completed_at.isoformat() if r.completed_at else None, "is_simulated": r.is_simulated}
            for name, vals in agg.items():
                n = sum(c for _, c in vals)
                point[name] = round(sum(mean * c for mean, c in vals) / n, 4)
                metrics.add(name)
            points.append(point)
            if r.regression and r.regression.get("regressed"):
                regressions.append({"run_id": str(r.id), "run_name": r.name, "completed_at": point["completed_at"],
                                    "metrics": r.regression.get("regressed_metrics", []), "baseline_run_id": r.regression.get("baseline_run_id")})
        return {"metrics": sorted(metrics), "points": points, "regressions": regressions}


def _r(v: float | None) -> float | None:
    return round(v, 1) if v is not None else None


def regroup(series: list[dict[str, Any]], period: str) -> list[dict[str, Any]]:
    """Roll daily buckets into ISO weeks or calendar months (for cost trends)."""
    if period == "day":
        return series
    out: dict[str, dict[str, Any]] = {}
    for row in series:
        dt = datetime.fromisoformat(row["bucket"])
        key = (dt - timedelta(days=dt.weekday())).strftime("%Y-%m-%dT00:00:00") if period == "week" else dt.strftime("%Y-%m-01T00:00:00")
        agg = out.setdefault(key, {"bucket": key, "requests": 0, "errors": 0, "input_tokens": 0, "output_tokens": 0, "cost": 0.0})
        for k in ("requests", "errors", "input_tokens", "output_tokens"):
            agg[k] += row.get(k, 0)
        agg["cost"] = round(agg["cost"] + row.get("cost", 0.0), 6)
    return list(out.values())
