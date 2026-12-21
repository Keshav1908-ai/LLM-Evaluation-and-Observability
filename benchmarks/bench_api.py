"""HTTP load benchmark for a running LLMInsight API.

Measures, against a live server (no in-process shortcuts):
  1. batched ingestion       POST /api/v1/traces/batch   (SDK-style batches)
  2. single-trace ingestion  POST /api/v1/traces
  3. reads                   trace list, trace detail, analytics overview, latency analytics
  4. evaluation throughput   dataset import -> evaluation on the mock provider (latency_scale=0, so this
                             measures the platform's own overhead, not a model)

It registers a throwaway user/org/project, so it never touches existing data. Results are written as JSON
and printed as a Markdown table. Usage:

    python benchmarks/bench_api.py --base-url http://127.0.0.1:8100 --label sqlite --out benchmarks/results/sqlite.json

The server should run without --reload and with RATE_LIMIT_ENABLED=false (otherwise you are measuring the
rate limiter). See benchmarks/README.md for the exact commands used for the published numbers.
"""

from __future__ import annotations

import argparse
import asyncio
import io
import json
import os
import platform
import random
import statistics
import subprocess
import sys
import time
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx

PASSWORD = "Bench-Password-2026!"


# ----------------------------------------------------------------------------------------------- helpers


def pct(values: list[float], p: float) -> float:
    if not values:
        return float("nan")
    s = sorted(values)
    k = (len(s) - 1) * p
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def summarize(name: str, latencies_ms: list[float], wall_s: float, units: int, unit: str, errors: int, concurrency: int) -> dict[str, Any]:
    return {
        "scenario": name,
        "requests": len(latencies_ms),
        "errors": errors,
        "concurrency": concurrency,
        "wall_s": round(wall_s, 3),
        "throughput": round(units / wall_s, 1) if wall_s else None,
        "throughput_unit": f"{unit}/s",
        "req_per_s": round(len(latencies_ms) / wall_s, 1) if wall_s else None,
        "p50_ms": round(pct(latencies_ms, 0.50), 1),
        "p95_ms": round(pct(latencies_ms, 0.95), 1),
        "p99_ms": round(pct(latencies_ms, 0.99), 1),
        "mean_ms": round(statistics.fmean(latencies_ms), 1) if latencies_ms else None,
    }


def make_trace(i: int, spans_per_trace: int, rng: random.Random) -> dict[str, Any]:
    """A realistic agent trace: root agent span, retrieval, N-2 LLM/tool spans with tokens and payloads."""
    start = datetime.now(UTC) - timedelta(minutes=rng.randint(1, 60 * 24 * 6))
    t = 0
    spans: list[dict[str, Any]] = []
    total = rng.randint(400, 4000)
    spans.append({"span_id": "root", "name": "agent", "type": "agent", "start_time": start.isoformat(),
                  "end_time": (start + timedelta(milliseconds=total)).isoformat()})
    step = total // max(1, spans_per_trace - 1)
    for j in range(1, spans_per_trace):
        kind = "retrieval" if j == 1 else rng.choice(["llm", "llm", "tool"])
        s0, s1 = start + timedelta(milliseconds=t), start + timedelta(milliseconds=t + step - 5)
        t += step
        span: dict[str, Any] = {"span_id": f"s{j}", "parent_span_id": "root", "name": f"{kind}-{j}", "type": kind,
                                "start_time": s0.isoformat(), "end_time": s1.isoformat()}
        if kind == "llm":
            span.update(provider="openai", model=rng.choice(["gpt-4o-mini", "gpt-4o"]), input_tokens=rng.randint(200, 2000),
                        output_tokens=rng.randint(20, 400), time_to_first_token_ms=rng.randint(80, 600),
                        input={"messages": [{"role": "user", "content": "How do I reset my password? " * 4}]},
                        output={"content": "Open Settings, choose Security, then Reset password. " * 3})
        if rng.random() < 0.05:
            span.update(status="error", error={"type": "RateLimitError", "message": "429", "category": "rate_limit"})
        spans.append(span)
    return {"trace_id": f"bench-{uuid.uuid4().hex}", "name": "support-agent", "environment": rng.choice(["production", "staging"]),
            "tags": ["bench"], "input": {"question": "How do I reset my password?"}, "output": {"answer": "Settings > Security."},
            "spans": spans}


async def run_concurrently(n: int, concurrency: int, fn) -> tuple[list[float], int, float]:  # type: ignore[no-untyped-def]
    latencies: list[float] = []
    errors = 0
    sem = asyncio.Semaphore(concurrency)

    async def one(i: int) -> None:
        nonlocal errors
        async with sem:
            t0 = time.perf_counter()
            ok = await fn(i)
            latencies.append((time.perf_counter() - t0) * 1000)
            if not ok:
                errors += 1

    t0 = time.perf_counter()
    await asyncio.gather(*(one(i) for i in range(n)))
    return latencies, errors, time.perf_counter() - t0


# ----------------------------------------------------------------------------------------------- setup


async def bootstrap(base: str) -> tuple[httpx.AsyncClient, str, str]:
    """Register a throwaway user + workspace; return (session client, project id, ingest API key)."""
    c = httpx.AsyncClient(base_url=base, timeout=120)

    def h(extra: dict[str, str] | None = None) -> dict[str, str]:
        out = {"X-CSRF-Token": c.cookies.get("llminsight_csrf") or ""}
        out.update(extra or {})
        return out

    email = f"bench-{uuid.uuid4().hex[:10]}@example.com"
    r = await c.post("/api/v1/auth/register", json={"email": email, "password": PASSWORD, "full_name": "Benchmark"})
    r.raise_for_status()
    r = await c.post("/api/v1/organizations", json={"name": "Benchmark", "project_name": "Benchmark"}, headers=h())
    r.raise_for_status()
    project_id = (await c.get("/api/v1/projects")).json()[0]["id"]
    c.headers["X-Project-ID"] = project_id
    r = await c.post(f"/api/v1/projects/{project_id}/api-keys", json={"name": "bench", "scopes": ["ingest", "read"]}, headers=h())
    r.raise_for_status()
    return c, project_id, r.json()["key"]


# ----------------------------------------------------------------------------------------------- scenarios


async def bench_ingest_batch(base: str, key: str, batches: int, batch_size: int, spans: int, concurrency: int) -> dict[str, Any]:
    rng = random.Random(1)
    payloads = [{"traces": [make_trace(b * batch_size + i, spans, rng) for i in range(batch_size)]} for b in range(batches)]
    async with httpx.AsyncClient(base_url=base, timeout=120, headers={"Authorization": f"Bearer {key}"},
                                 limits=httpx.Limits(max_connections=concurrency)) as c:

        async def send(i: int) -> bool:
            r = await c.post("/api/v1/traces/batch", json=payloads[i])
            return r.status_code == 202

        lat, err, wall = await run_concurrently(batches, concurrency, send)
    res = summarize(f"ingest batch ({batch_size} traces x {spans} spans)", lat, wall, batches * batch_size, "traces", err, concurrency)
    res["spans_per_s"] = round(batches * batch_size * spans / wall, 1)
    return res


async def bench_ingest_single(base: str, key: str, n: int, spans: int, concurrency: int) -> dict[str, Any]:
    rng = random.Random(2)
    payloads = [make_trace(i, spans, rng) for i in range(n)]
    async with httpx.AsyncClient(base_url=base, timeout=120, headers={"Authorization": f"Bearer {key}"},
                                 limits=httpx.Limits(max_connections=concurrency)) as c:

        async def send(i: int) -> bool:
            r = await c.post("/api/v1/traces", json=payloads[i])
            return r.status_code in (200, 202)

        lat, err, wall = await run_concurrently(n, concurrency, send)
    return summarize(f"ingest single trace ({spans} spans)", lat, wall, n, "traces", err, concurrency)


async def bench_reads(base: str, key: str, n: int, concurrency: int) -> list[dict[str, Any]]:
    out = []
    async with httpx.AsyncClient(base_url=base, timeout=120, headers={"Authorization": f"Bearer {key}"},
                                 limits=httpx.Limits(max_connections=concurrency)) as c:
        listing = (await c.get("/api/v1/traces", params={"limit": 50})).json()
        ids = [t["id"] for t in listing["items"]]
        scenarios = [
            ("GET /traces?limit=50", lambda i: c.get("/api/v1/traces", params={"limit": 50})),
            ("GET /traces?limit=50&status=error", lambda i: c.get("/api/v1/traces", params={"limit": 50, "status": "error"})),
            ("GET /traces/{id} (detail + spans)", lambda i: c.get(f"/api/v1/traces/{ids[i % len(ids)]}")),
            ("GET /analytics/overview?range=7d", lambda i: c.get("/api/v1/analytics/overview", params={"range": "7d"})),
            ("GET /analytics/latency?range=7d", lambda i: c.get("/api/v1/analytics/latency", params={"range": "7d"})),
        ]
        for name, call in scenarios:
            async def send(i: int, call=call) -> bool:  # type: ignore[no-untyped-def]
                r = await call(i)
                return r.status_code == 200

            await send(0)  # warm-up
            lat, err, wall = await run_concurrently(n, concurrency, send)
            out.append(summarize(name, lat, wall, n, "req", err, concurrency))
    return out


async def bench_evaluation(c: httpx.AsyncClient, records: int, models: int, metrics: list[str]) -> dict[str, Any]:
    csrf = {"X-CSRF-Token": c.cookies.get("llminsight_csrf") or ""}
    providers = (await c.get("/api/v1/providers")).json()
    mock = next(p for p in providers if p["provider"] == "mock")
    rows = [{"input": {"question": f"How long do reset links last? ({i})"}, "expected_output": "Reset links expire after 30 minutes.",
             "reference_context": ["Reset links expire after 30 minutes.", "Passwords must be 12 characters."]} for i in range(records)]
    data = ("\n".join(json.dumps(r) for r in rows)).encode()
    rep = await c.post("/api/v1/datasets/import", files={"file": ("bench.jsonl", io.BytesIO(data), "application/x-ndjson")},
                       data={"name": f"bench-{uuid.uuid4().hex[:6]}"}, headers=csrf)
    rep.raise_for_status()
    model_ids = ["mock-small", "mock-medium", "mock-large"][:models]
    t0 = time.perf_counter()
    r = await c.post("/api/v1/evaluations", headers=csrf, json={
        "name": "benchmark", "dataset_id": rep.json()["dataset_id"],
        "targets": [{"provider_connection_id": mock["id"], "model": m} for m in model_ids],
        "metrics": [{"name": m} for m in metrics], "concurrency": 8,
    })
    r.raise_for_status()
    run_id = r.json()["id"]
    while True:
        p = (await c.get(f"/api/v1/evaluations/{run_id}/progress")).json()
        if p["status"] in ("completed", "failed", "cancelled"):
            break
        await asyncio.sleep(0.2)
    wall = time.perf_counter() - t0
    items = records * models
    return {"scenario": f"evaluation: {records} records x {models} models x {len(metrics)} metrics (mock provider, no simulated latency)",
            "status": p["status"], "items": items, "metric_scores": items * len(metrics), "wall_s": round(wall, 2),
            "throughput": round(items / wall, 1), "throughput_unit": "items/s"}


# ----------------------------------------------------------------------------------------------- main


def environment(label: str, base: str) -> dict[str, Any]:
    sha = None
    try:
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=False).stdout.strip() or None
    except OSError:
        pass
    return {"label": label, "base_url": base, "measured_at": datetime.now(UTC).isoformat(timespec="seconds"), "git_sha": sha,
            "python": sys.version.split()[0], "platform": platform.platform(), "machine": platform.processor() or platform.machine(),
            "cpu_count": os.cpu_count()}


def markdown(results: dict[str, Any]) -> str:
    lines = ["| Scenario | Requests | Conc. | Throughput | p50 | p95 | p99 | Errors |", "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for r in results["http"]:
        extra = f" ({r['spans_per_s']:,} spans/s)" if "spans_per_s" in r else ""
        lines.append(f"| {r['scenario']} | {r['requests']:,} | {r['concurrency']} | {r['throughput']:,} {r['throughput_unit']}{extra} | "
                     f"{r['p50_ms']} ms | {r['p95_ms']} ms | {r['p99_ms']} ms | {r['errors']} |")
    e = results.get("evaluation")
    if e:
        lines += ["", f"Evaluation: {e['scenario']}: {e['items']} items / {e['metric_scores']} metric scores in {e['wall_s']} s "
                      f"= **{e['throughput']} items/s** (status: {e['status']})."]
    return "\n".join(lines)


async def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default="http://127.0.0.1:8100")
    ap.add_argument("--label", default="local")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--batches", type=int, default=200)
    ap.add_argument("--batch-size", type=int, default=50)
    ap.add_argument("--spans", type=int, default=6)
    ap.add_argument("--single", type=int, default=1000)
    ap.add_argument("--reads", type=int, default=300)
    ap.add_argument("--concurrency", type=int, default=8)
    ap.add_argument("--eval-records", type=int, default=200)
    ap.add_argument("--skip-eval", action="store_true")
    a = ap.parse_args()

    session, _, key = await bootstrap(a.base_url)
    results: dict[str, Any] = {"environment": environment(a.label, a.base_url), "http": []}
    print(f"[bench] batched ingestion: {a.batches} x {a.batch_size} traces", flush=True)
    results["http"].append(await bench_ingest_batch(a.base_url, key, a.batches, a.batch_size, a.spans, a.concurrency))
    print(f"[bench] single ingestion: {a.single} traces", flush=True)
    results["http"].append(await bench_ingest_single(a.base_url, key, a.single, a.spans, a.concurrency * 2))
    print("[bench] reads", flush=True)
    results["http"] += await bench_reads(a.base_url, key, a.reads, a.concurrency)
    if not a.skip_eval:
        print("[bench] evaluation", flush=True)
        results["evaluation"] = await bench_evaluation(session, a.eval_records, 2, ["exact_match", "token_f1", "faithfulness", "answer_relevance"])
    await session.aclose()
    results["dataset_size_traces"] = a.batches * a.batch_size + a.single
    md = markdown(results)
    results["markdown"] = md
    print("\n" + md)
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(results, indent=2), encoding="utf-8")
        print(f"\nwrote {a.out}")


if __name__ == "__main__":
    asyncio.run(main())
