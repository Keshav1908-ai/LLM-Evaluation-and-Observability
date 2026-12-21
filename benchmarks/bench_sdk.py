"""Caller-side overhead of the Python SDK.

Each "request" is an agent function calling a retrieval function and an LLM function (3 spans, small payloads).
We time N requests on the calling thread in four configurations:

  baseline       the same functions without instrumentation
  disabled       SDK imported, no API key (instrumentation is a no-op)
  memory         full span capture, delivered to an in-memory transport (pure SDK cost)
  server-down    full span capture, HTTP transport pointed at a closed port (shows delivery never blocks callers)

Usage:  python benchmarks/bench_sdk.py [--n 20000] [--out benchmarks/results/sdk.json]
"""

from __future__ import annotations

import argparse
import json
import platform
import statistics
import sys
import time
from pathlib import Path
from typing import Any

from llminsight import LLMInsight, MemoryTransport


def make_app(client: LLMInsight | None):  # type: ignore[no-untyped-def]
    def deco(**kw: Any):  # type: ignore[no-untyped-def]
        return (lambda f: f) if client is None else client.observe(**kw)

    @deco(type="retrieval")
    def retrieve(q: str) -> list[str]:
        return [q[:10], "doc-2", "doc-3"]

    @deco(type="llm", name="generate")
    def generate(q: str, docs: list[str]) -> str:
        return f"answer to {q} using {len(docs)} docs"

    @deco(type="agent")
    def answer(q: str) -> str:
        return generate(q, retrieve(q))

    return answer


def run(answer, n: int) -> list[float]:  # type: ignore[no-untyped-def]
    for i in range(500):  # warm-up
        answer(f"warm {i}")
    out = []
    for i in range(n):
        t0 = time.perf_counter_ns()
        answer(f"How do I reset my password? #{i}")
        out.append((time.perf_counter_ns() - t0) / 1000)  # µs
    return out


def stats(name: str, us: list[float]) -> dict[str, Any]:
    s = sorted(us)
    return {"config": name, "n": len(us), "mean_us": round(statistics.fmean(us), 2), "p50_us": round(s[len(s) // 2], 2),
            "p99_us": round(s[int(len(s) * 0.99)], 2), "max_us": round(s[-1], 1)}


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--n", type=int, default=20_000)
    ap.add_argument("--out", type=Path)
    a = ap.parse_args()

    results = []
    results.append(stats("baseline (no SDK)", run(make_app(None), a.n)))

    disabled = LLMInsight(api_key=None, host="http://127.0.0.1:9")
    results.append(stats("SDK disabled (no API key)", run(make_app(disabled), a.n)))

    mem = MemoryTransport()
    memory = LLMInsight(api_key="lli_bench", transport=mem, flush_interval=0.05)
    results.append(stats("SDK enabled, in-memory transport", run(make_app(memory), a.n)))
    memory.flush(10)
    captured = len(mem.payloads)  # one payload per trace

    down = LLMInsight(api_key="lli_bench", host="http://127.0.0.1:9", flush_interval=0.05, max_retries=1, timeout=0.5)
    t0 = time.perf_counter()
    results.append(stats("SDK enabled, server unreachable", run(make_app(down), a.n)))
    down_wall = time.perf_counter() - t0
    down.shutdown(timeout=1)

    base = results[0]["mean_us"]
    for r in results:
        r["overhead_us_per_request"] = round(r["mean_us"] - base, 2)
        r["overhead_us_per_span"] = round((r["mean_us"] - base) / 3, 2)

    out = {"environment": {"python": sys.version.split()[0], "platform": platform.platform(), "machine": platform.processor()},
           "requests": a.n, "spans_per_request": 3, "traces_captured_in_memory": captured,
           "server_unreachable_wall_s": round(down_wall, 2), "results": results}
    lines = ["| Configuration | mean / request | p50 | p99 | overhead / span |", "|---|---:|---:|---:|---:|"]
    for r in results:
        lines.append(f"| {r['config']} | {r['mean_us']} µs | {r['p50_us']} µs | {r['p99_us']} µs | {r['overhead_us_per_span']} µs |")
    out["markdown"] = "\n".join(lines)
    print(out["markdown"])
    print(f"\ncaptured {captured} traces in memory; server-unreachable run of {a.n} requests took {down_wall:.2f} s wall")
    if a.out:
        a.out.parent.mkdir(parents=True, exist_ok=True)
        a.out.write_text(json.dumps(out, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
