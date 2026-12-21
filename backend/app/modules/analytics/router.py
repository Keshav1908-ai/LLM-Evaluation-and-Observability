from __future__ import annotations

import csv
import io
import json
from datetime import datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse

from app.core.deps import DbSession, ProjectCtx
from app.core.errors import ValidationAppError
from app.core.utils import pick_granularity, resolve_time_window
from app.modules.analytics.service import AnalyticsService, Scope, regroup

router = APIRouter(prefix="/analytics", tags=["analytics"])


def scope_params(
    ctx: ProjectCtx,
    range: Annotated[str | None, Query(description="1h | 24h | 7d | 30d | 90d")] = "24h",
    start: datetime | None = None,
    end: datetime | None = None,
    environment: Annotated[list[str], Query()] = [],  # noqa: B006
    model: Annotated[list[str], Query()] = [],  # noqa: B006
    provider: Annotated[list[str], Query()] = [],  # noqa: B006
) -> Scope:
    s, e = resolve_time_window(range, start, end)
    return Scope(project_id=ctx.project_id, start=s, end=e, environments=environment, models=model, providers=provider)


ScopeDep = Annotated[Scope, Depends(scope_params)]
Gran = Literal["auto", "minute", "hour", "day"]


def _gran(s: Scope, g: str) -> str:
    gran = pick_granularity(s.start, s.end) if g == "auto" else g
    buckets = (s.end - s.start).total_seconds() / {"minute": 60, "hour": 3600, "day": 86400}[gran]
    if buckets > 2000:
        raise ValidationAppError("Too many buckets; choose a coarser granularity")
    return gran


def _window(s: Scope, gran: str | None = None) -> dict[str, Any]:
    return {"start": s.start.isoformat(), "end": s.end.isoformat(), **({"granularity": gran} if gran else {})}


@router.get("/overview")
async def overview(s: ScopeDep, db: DbSession, granularity: Gran = "auto") -> dict[str, Any]:
    svc = AnalyticsService(db)
    gran = _gran(s, granularity)
    return {
        "window": _window(s, gran),
        "totals": await svc.overview(s),
        "series": await svc.request_series(s, gran),
        "latency_series": await svc.latency_series(s, gran),
        "models": await svc.breakdown(s, "model"),
        "providers": await svc.breakdown(s, "provider"),
    }


@router.get("/requests")
async def requests(s: ScopeDep, db: DbSession, granularity: Gran = "auto") -> dict[str, Any]:
    svc = AnalyticsService(db)
    gran = _gran(s, granularity)
    series = await svc.request_series(s, gran)
    hours = max((s.end - s.start).total_seconds() / 3600, 1 / 60)
    total = sum(r["requests"] for r in series)
    return {
        "window": _window(s, gran),
        "series": series,
        "throughput": {"requests_per_hour": round(total / hours, 2), "requests_per_minute": round(total / hours / 60, 3),
                       "peak_rpm": max((r["rpm"] for r in series), default=0)},
        "by_environment": await svc.breakdown(s, "environment"),
    }


@router.get("/latency")
async def latency(s: ScopeDep, db: DbSession, granularity: Gran = "auto") -> dict[str, Any]:
    svc = AnalyticsService(db)
    gran = _gran(s, granularity)
    totals = await svc.totals(s)
    return {
        "window": _window(s, gran),
        "percentiles": {k: totals[k] for k in ("latency_p50_ms", "latency_p90_ms", "latency_p95_ms", "latency_p99_ms", "avg_latency_ms")},
        "series": await svc.latency_series(s, gran),
        "histogram": await svc.latency_histogram(s),
        "slow_spans": await svc.slow_spans(s),
    }


@router.get("/tokens")
async def tokens(s: ScopeDep, db: DbSession, granularity: Gran = "auto") -> dict[str, Any]:
    svc = AnalyticsService(db)
    gran = _gran(s, granularity)
    series = await svc.request_series(s, gran)
    return {
        "window": _window(s, gran),
        "series": [{"bucket": r["bucket"], "input_tokens": r["input_tokens"], "output_tokens": r["output_tokens"]} for r in series],
        "totals": {k: v for k, v in (await svc.totals(s)).items() if k.endswith("tokens")},
        "by_model": await svc.breakdown(s, "model"),
    }


@router.get("/cost")
async def cost(s: ScopeDep, db: DbSession, period: Literal["auto", "day", "week", "month"] = "auto") -> dict[str, Any]:
    svc = AnalyticsService(db)
    if period == "auto":
        gran = _gran(s, "auto")
        series = await svc.request_series(s, gran)
    else:
        gran = "day"
        series = regroup(await svc.request_series(s, "day"), period)
    totals = await svc.totals(s)
    return {
        "window": _window(s, gran if period == "auto" else period),
        "is_estimate": True,
        "disclaimer": "Estimated from token usage and the versioned price list; not provider billing.",
        "total": totals["estimated_cost"],
        "series": [{"bucket": r["bucket"], "cost": r["cost"]} for r in series],
        "by_provider": await svc.breakdown(s, "provider"),
        "by_model": await svc.breakdown(s, "model"),
        "by_environment": await svc.breakdown(s, "environment"),
        "by_prompt": await svc.breakdown(s, "prompt"),
        "by_tag": await svc.breakdown(s, "tag"),
    }


@router.get("/quality")
async def quality(s: ScopeDep, db: DbSession) -> dict[str, Any]:
    svc = AnalyticsService(db)
    return {"window": _window(s), **await svc.quality_series(s), **await svc.quality_pass_rate(s)}


@router.get("/errors")
async def errors(s: ScopeDep, db: DbSession, granularity: Gran = "auto") -> dict[str, Any]:
    from sqlalchemy import select

    from app.models import Span

    svc = AnalyticsService(db)
    gran = _gran(s, granularity)
    series = await svc.request_series(s, gran)
    q = svc._span_scope(select(Span.error, Span.name, Span.model_identifier), s).where(Span.status == "error")
    cats: dict[str, int] = {}
    top: dict[str, dict[str, Any]] = {}
    # Spans in error state without an error payload are almost always parents propagating a child's
    # failure; counting them would double-count the root cause under "unknown".
    without_details = 0
    for err, name, model in (await db.execute(q.limit(5000))).all():
        if not err:
            without_details += 1
            continue
        cat = err.get("category") or err.get("type") or "unknown"
        cats[cat] = cats.get(cat, 0) + 1
        msg = (err.get("message") or "")[:160]
        key = f"{cat}|{msg}"
        entry = top.setdefault(key, {"category": cat, "message": msg, "count": 0, "span": name, "model": model})
        entry["count"] += 1
    return {
        "window": _window(s, gran),
        "series": [{"bucket": r["bucket"], "errors": r["errors"], "error_rate": r["error_rate"]} for r in series],
        "error_spans_without_details": without_details,
        "by_category": sorted(({"category": k, "count": v} for k, v in cats.items()), key=lambda x: -x["count"]),
        "top_errors": sorted(top.values(), key=lambda x: -x["count"])[:20],
    }


@router.get("/models")
async def models(s: ScopeDep, db: DbSession) -> dict[str, Any]:
    return {"window": _window(s), "models": await AnalyticsService(db).models(s)}


@router.get("/report")
async def report(s: ScopeDep, db: DbSession, format: Literal["md", "json", "csv"] = "md") -> StreamingResponse:
    """Downloadable activity + evaluation report for the selected window."""
    svc = AnalyticsService(db)
    totals = await svc.overview(s)
    model_rows = await svc.models(s)
    quality = await svc.quality_series(s)
    cost_by_model = await svc.breakdown(s, "model")
    if format == "json":
        body = json.dumps({"window": _window(s), "totals": totals, "models": model_rows, "quality": quality, "cost_by_model": cost_by_model}, indent=2, default=str)
        media, ext = "application/json", "json"
    elif format == "csv":
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(["provider", "model", "requests", "error_rate", "latency_p50_ms", "latency_p95_ms", "input_tokens", "output_tokens", "estimated_cost"])
        for m in model_rows:
            w.writerow([m["provider"], m["model"], m["requests"], m["error_rate"], m["latency_p50_ms"], m["latency_p95_ms"], m["input_tokens"], m["output_tokens"], m["cost"]])
        body, media, ext = buf.getvalue(), "text/csv", "csv"
    else:
        t = totals
        lines = [
            "# LLMInsight report",
            f"Window: {s.start:%Y-%m-%d %H:%M} → {s.end:%Y-%m-%d %H:%M} UTC",
            "",
            "## Activity",
            f"- Requests: {t['requests']} ({t['failed']} failed, error rate {t['error_rate']:.2%})",
            f"- Latency: avg {t['avg_latency_ms']} ms · p50 {t['latency_p50_ms']} · p95 {t['latency_p95_ms']} · p99 {t['latency_p99_ms']} ms",
            f"- Tokens: {t['input_tokens']:,} in / {t['output_tokens']:,} out",
            f"- Estimated cost: ${t['estimated_cost']:.4f} (estimate from versioned price list, not provider billing)",
            f"- Open alerts: {t['open_alerts']}",
            "",
            "## Models",
            "| Provider | Model | Requests | Error rate | p50 ms | p95 ms | Est. cost |",
            "|---|---|---:|---:|---:|---:|---:|",
            *[f"| {m['provider']} | {m['model']} | {m['requests']} | {m['error_rate']:.2%} | {m['latency_p50_ms']} | {m['latency_p95_ms']} | ${m['cost']:.4f} |" for m in model_rows],
            "",
            "## Evaluation quality",
            f"- Completed runs: {t['eval_runs']}; metric checks passing threshold: {('%.1f%%' % (t['eval_pass_rate'] * 100)) if t['eval_pass_rate'] is not None else 'n/a'}"
            + (" (includes simulated runs)" if t["eval_includes_simulated"] else ""),
            *[f"- Regression in **{r['run_name']}**: {', '.join(r['metrics'])}" for r in quality["regressions"]],
        ]
        if totals.get("demo_traces"):
            lines += ["", f"> Note: {totals['demo_traces']} traces in this window are synthetic demonstration data."]
        body, media, ext = "\n".join(lines) + "\n", "text/markdown", "md"
    return StreamingResponse(iter([body]), media_type=media, headers={"Content-Disposition": f'attachment; filename="llminsight-report.{ext}"'})
