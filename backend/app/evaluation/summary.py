"""Aggregation of record-level evaluation results into run summaries and regression comparisons."""

from __future__ import annotations

import math
import statistics
from collections import defaultdict
from typing import Any


def percentile(values: list[float], p: float, *, presorted: bool = False) -> float | None:
    """Linear-interpolated percentile (same definition as PostgreSQL percentile_cont)."""
    if not values:
        return None
    s = values if presorted else sorted(values)
    if len(s) == 1:
        return float(s[0])
    k = (len(s) - 1) * p
    lo, hi = math.floor(k), math.ceil(k)
    if lo == hi:
        return float(s[int(k)])
    return float(s[lo] + (s[hi] - s[lo]) * (k - lo))


def histogram(values: list[float], bins: int = 10) -> list[int]:
    counts = [0] * bins
    for v in values:
        idx = min(bins - 1, max(0, int(v * bins)))
        counts[idx] += 1
    return counts


def _round(v: float | None, n: int = 4) -> float | None:
    return None if v is None else round(v, n)


def summarize(results: list[dict[str, Any]], metric_cfg: list[dict[str, Any]]) -> dict[str, Any]:
    """`results` are plain dicts with keys: variant_key, status, metric_results, latency, ttft, in_tok, out_tok, cost, weighted."""
    by_variant: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for r in results:
        by_variant[r["variant_key"]].append(r)
    thresholds = {m["name"]: m.get("threshold") for m in metric_cfg}

    variants: dict[str, Any] = {}
    for key, rows in by_variant.items():
        ok = [r for r in rows if r["status"] == "completed"]
        failed = [r for r in rows if r["status"] == "failed"]
        metrics: dict[str, Any] = {}
        for m in metric_cfg:
            name = m["name"]
            scores = [
                float(r["metric_results"][name]["score"])
                for r in ok
                if name in r["metric_results"] and r["metric_results"][name].get("score") is not None
            ]
            skipped = sum(1 for r in ok if name in r["metric_results"] and r["metric_results"][name].get("score") is None)
            thr = thresholds.get(name)
            metrics[name] = {
                "n": len(scores),
                "skipped": skipped,
                "mean": _round(statistics.fmean(scores)) if scores else None,
                "median": _round(statistics.median(scores)) if scores else None,
                "p10": _round(percentile(scores, 0.10)),
                "min": _round(min(scores)) if scores else None,
                "max": _round(max(scores)) if scores else None,
                "stdev": _round(statistics.pstdev(scores)) if len(scores) > 1 else (0.0 if scores else None),
                "pass_rate": _round(sum(1 for s in scores if s >= thr) / len(scores)) if scores and thr is not None else None,
                "threshold": thr,
                "histogram": histogram(scores),
            }
        lat = [float(r["latency"]) for r in ok if r.get("latency") is not None]
        ttft = [float(r["ttft"]) for r in ok if r.get("ttft") is not None]
        weighted = [float(r["weighted"]) for r in ok if r.get("weighted") is not None]
        in_tok = sum(int(r.get("in_tok") or 0) for r in ok)
        out_tok = sum(int(r.get("out_tok") or 0) for r in ok)
        costs = [float(r["cost"]) for r in ok if r.get("cost") is not None]
        sample = rows[0]
        variants[key] = {
            "variant_key": key,
            "model": sample.get("model"),
            "provider": sample.get("provider"),
            "prompt_version_id": sample.get("prompt_version_id"),
            "total": len(rows),
            "completed": len(ok),
            "failed": len(failed),
            "failure_rate": _round(len(failed) / len(rows)) if rows else None,
            "metrics": metrics,
            "weighted_score": _round(statistics.fmean(weighted)) if weighted else None,
            "latency_ms": {
                "mean": _round(statistics.fmean(lat), 1) if lat else None,
                "p50": _round(percentile(lat, 0.5), 1),
                "p90": _round(percentile(lat, 0.9), 1),
                "p95": _round(percentile(lat, 0.95), 1),
            },
            "ttft_ms": {"p50": _round(percentile(ttft, 0.5), 1), "p95": _round(percentile(ttft, 0.95), 1)},
            "tokens": {
                "input_total": in_tok,
                "output_total": out_tok,
                "mean_output": _round(out_tok / len(ok), 1) if ok else None,
                "throughput_tokens_per_s": _round(out_tok / (sum(lat) / 1000), 1) if lat and sum(lat) > 0 else None,
            },
            "cost": {
                "total": _round(sum(costs), 8) if costs else None,
                "per_item": _round(sum(costs) / len(costs), 8) if costs else None,
                "is_estimate": True,
            },
        }
    return {"variants": variants, "result_count": len(results)}


def _variant_identity(v: dict[str, Any]) -> str:
    return f"{v.get('provider')}:{v.get('model')}"


def compare_to_baseline(
    current: dict[str, Any],
    baseline: dict[str, Any],
    *,
    absolute: float = 0.05,
    percentage: float = 10.0,
    metrics: list[str] | None = None,
    record_deltas: dict[str, list[dict[str, Any]]] | None = None,
) -> dict[str, Any]:
    """Flag a regression when a metric mean drops by more than `absolute` OR by more than `percentage` %."""
    cur_v = current.get("variants", {})
    base_v = baseline.get("variants", {})
    base_by_identity = {_variant_identity(v): v for v in base_v.values()}
    comparisons = []
    for key, v in cur_v.items():
        b = base_by_identity.get(_variant_identity(v))
        if b is None and len(base_v) == 1:
            b = next(iter(base_v.values()))
        if b is None:
            continue
        for name, stats in v["metrics"].items():
            if metrics and name not in metrics:
                continue
            bm = b["metrics"].get(name)
            if not bm or stats.get("mean") is None or bm.get("mean") is None:
                continue
            delta = stats["mean"] - bm["mean"]
            pct = (delta / bm["mean"] * 100) if bm["mean"] else None
            regressed = delta < -absolute or (pct is not None and pct < -percentage)
            comparisons.append(
                {
                    "variant_key": key,
                    "baseline_variant_key": b["variant_key"],
                    "metric": name,
                    "baseline": bm["mean"],
                    "current": stats["mean"],
                    "delta": round(delta, 4),
                    "pct_change": round(pct, 2) if pct is not None else None,
                    "regressed": regressed,
                }
            )
    return {
        "thresholds": {"absolute": absolute, "percentage": percentage},
        "comparisons": comparisons,
        "regressed": any(c["regressed"] for c in comparisons),
        "regressed_metrics": sorted({c["metric"] for c in comparisons if c["regressed"]}),
        "record_regressions": record_deltas or {},
    }
