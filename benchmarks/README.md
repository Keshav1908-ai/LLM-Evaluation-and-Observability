# Benchmarks

Every number here was measured against a running server, using the scripts in this folder. The raw JSON for each run is in [results/](results/), together with the machine, git SHA and timestamp.

These numbers come from a laptop running the **zero-infrastructure SQLite mode**. Read them as a floor for local development, not as a capacity statement for a PostgreSQL deployment.

## API: `bench_api.py`

The script registers a throwaway user and project, then measures against a live server:

- batched and single-trace ingestion
- trace list and detail reads
- the two heaviest analytics endpoints
- an evaluation run on the mock provider

The evaluation uses no simulated latency, so it measures the platform's own overhead rather than a model's.

```bash
# terminal 1: fresh database, no rate limiter, no --reload
cd backend
DATABASE_URL=sqlite+aiosqlite:///./bench.db RATE_LIMIT_ENABLED=false LOG_LEVEL=WARNING \
  .venv/bin/python -m uvicorn app.main:app --host 127.0.0.1 --port 8100

# terminal 2
backend/.venv/bin/python benchmarks/bench_api.py --base-url http://127.0.0.1:8100 --label sqlite --out benchmarks/results/sqlite.json
```

Defaults:

- 200 batches of 50 traces, then 1,000 single traces; every trace has 6 spans. That is 11,000 traces and 66,000 spans in the 7-day window.
- 300 requests for each read scenario, at concurrency 8 (16 for single ingestion).

### Current: [results/sqlite.json](results/sqlite.json)

Measured 2026-12-22. Windows 11, Intel 16 logical CPUs, Python 3.12.6, one uvicorn worker.

| Scenario | Requests | Conc. | Throughput | p50 | p95 | p99 | Errors |
|---|---:|---:|---:|---:|---:|---:|---:|
| ingest batch (50 traces x 6 spans) | 200 | 8 | 271.1 traces/s (1,626.7 spans/s) | 650.0 ms | 5011.4 ms | 7844.7 ms | 0 |
| ingest single trace (6 spans) | 1,000 | 16 | 63.5 traces/s | 42.4 ms | 1138.3 ms | 4575.5 ms | 0 |
| GET /traces?limit=50 | 300 | 8 | 28.9 req/s | 294.8 ms | 343.2 ms | 365.1 ms | 0 |
| GET /traces?limit=50&status=error | 300 | 8 | 65.4 req/s | 127.2 ms | 175.7 ms | 199.8 ms | 0 |
| GET /traces/{id} (detail + spans) | 300 | 8 | 155.3 req/s | 47.8 ms | 78.0 ms | 101.6 ms | 0 |
| GET /analytics/overview?range=7d | 300 | 8 | 1.6 req/s | 5116.1 ms | 5695.9 ms | 6060.4 ms | 0 |
| GET /analytics/latency?range=7d | 300 | 8 | 0.5 req/s | 15085.9 ms | 16909.6 ms | 17318.7 ms | 0 |

Evaluation, 200 records × 2 models × 4 metrics (400 items, 1,600 metric scores): **169.9 items/s**, 2.35 s wall.

### Three runs, same workload

| Scenario (p50) | [before indexes](results/sqlite-before-indexes.json) (`aaa60c1`) | [before analytics fix](results/sqlite-before-analytics-fix.json) (`e2a2ca9`) | [current](results/sqlite.json) |
|---|---:|---:|---:|
| ingest batch | 541.7 ms | 789.7 ms | 650.0 ms |
| ingest single | 77.8 ms | 63.3 ms | 42.4 ms |
| GET /traces?limit=50 | 335.1 ms | 263.7 ms | 294.8 ms |
| GET /traces/{id} | 62.9 ms | 56.0 ms | 47.8 ms |
| GET /analytics/overview | 2895.2 ms | 6646.3 ms | 5116.1 ms |
| GET /analytics/latency | 22264.2 ms | 45496.5 ms | 15085.9 ms |
| evaluation throughput | 129.2 items/s | 37.4 items/s | 169.9 items/s |

What changed between the runs:

- **Analytics fix.** On SQLite, `slow_spans` and per-model health used to load every span row in the window, cost and status included, into Python. Each single request spent about 1.4 s and 0.9 s there. Counts, sums, averages and error rates are now computed in SQL. Only the value column needed for exact percentiles is fetched, already sorted. With the same data that is 0.43 s and 0.34 s, and the outputs are identical.
- **Run-to-run noise is large** on a laptop, which shares the machine with whatever else is running. Ingestion and evaluation in particular moved in both directions between runs without related code changes. Compare orders of magnitude, not single digits.

### What this says

- **Ingestion and trace reads are fine for local and small-team use.** Single-trace ingestion sustains about 60 traces/s; batched ingestion (what the SDKs send) about 270 traces/s, or 1,600 spans/s. Trace detail is under 100 ms at p95.
- **Analytics on SQLite does not scale with concurrency.** The exact percentiles over 66,000 spans run as Python work in one process, so eight concurrent dashboard loads queue behind each other. A single request takes about 1–2 s; under concurrency 8, p50 is 5 s (overview) and 15 s (latency). This is the known limit of SQLite mode. On PostgreSQL, percentiles run in SQL (`percentile_cont`), and the planned fix is rollup tables (see the [roadmap](../docs/DEVELOPMENT_ROADMAP.md)).
- **Tail latency on ingestion** (p95 1–5 s) comes from SQLite's single writer. Concurrent write transactions wait on each other's locks.

## SDK overhead: `bench_sdk.py`

This measures the in-process cost of the Python SDK on a 3-span request handler: SDK disabled, delivery to memory, and delivery to an unreachable server.

```bash
backend/.venv/bin/python benchmarks/bench_sdk.py --out benchmarks/results/sdk.json
```

From [results/sdk.json](results/sdk.json):

| Configuration | mean / request | p50 | p99 | overhead / span |
|---|---:|---:|---:|---:|
| baseline (no SDK) | 0.7 µs | 0.7 µs | 1.6 µs | 0.0 µs |
| SDK disabled (no API key) | 20.77 µs | 23.2 µs | 46.4 µs | 6.69 µs |
| SDK enabled, in-memory transport | 163.43 µs | 157.3 µs | 364.9 µs | 54.24 µs |
| SDK enabled, server unreachable | 160.61 µs | 155.3 µs | 385.9 µs | 53.3 µs |

About 55 µs per span when enabled, and the same when the server is down: delivery happens off the request path.

## k6

[k6/ingest.js](k6/ingest.js) is a k6 scenario (ingest plus trace list) for teams that standardise on k6. None of the numbers above were produced with it.

```bash
k6 run -e BASE_URL=http://127.0.0.1:8000 -e API_KEY=lli_... benchmarks/k6/ingest.js
```
