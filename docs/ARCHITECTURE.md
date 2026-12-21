# LLMInsight — Architecture

## 1. Goals and constraints

| Constraint | Consequence |
|---|---|
| Local-first, Docker optional | Backend runs on PostgreSQL + Redis in production config, but falls back to SQLite + an in-process job runner when neither is available. The same code paths are used in both modes. |
| Works without paid API keys | Every provider path has a deterministic **mock** adapter; evaluations run against the mock are flagged `is_simulated=true` end to end (DB → API → UI badge). |
| Modular monolith | One deployable FastAPI process + one worker process. Domains are isolated packages that communicate through service interfaces, so tracing ingestion, evaluation workers or analytics can be split out later. |
| Tenant isolation is non-negotiable | Every project-scoped query goes through a `ProjectContext` dependency that has already verified membership and permission; repositories always filter by `project_id`. |

## 2. System overview

```
             ┌──────────────────────────────┐
 Browser ───►│ Next.js (App Router) :3000    │  /api/* rewritten (same-origin cookies)
             └──────────────┬───────────────┘
                            │ HTTP (cookie session + CSRF header)
 SDK / OTLP ───────────────►│ HTTP (Bearer project API key)
                            ▼
             ┌──────────────────────────────┐        ┌─────────────────────┐
             │ FastAPI app :8000             │◄──────►│ PostgreSQL / SQLite │
             │  routers → services → repos   │        └─────────────────────┘
             │  provider adapters            │        ┌─────────────────────┐
             │  evaluation engine            │◄──────►│ Redis (optional)    │
             └──────────────┬───────────────┘        └─────────▲───────────┘
                            │ enqueue job                         │
                            ▼                                     │
             ┌──────────────────────────────┐                    │
             │ Worker: ARQ (Redis) or        │────────────────────┘
             │ in-process asyncio runner     │  evaluation runs, alert sweeps,
             └──────────────────────────────┘  regression detection, retention
```

## 3. Backend layout

```
backend/app/
  main.py                 app factory, middleware, router registration
  core/                   config, db, security, crypto, errors, logging,
                          pagination, rate limiting, redaction, telemetry, deps
  models/                 SQLAlchemy models (one module per domain)
  modules/<domain>/       router.py · service.py · repository.py · schemas.py
     auth, organizations, projects, api_keys, providers, models_catalog,
     tracing, otel, prompts, datasets, evaluations, experiments,
     analytics, alerts, notifications, audit, settings, search, jobs
  integrations/providers/ base.py + openai, anthropic, gemini, ollama,
                          openai_compatible, mock adapters + registry
  evaluation/             metrics/ (pure functions), registry, engine, judge
  jobs/                   queue abstraction (ARQ | inline), task functions, worker
  seed/                   deterministic demo-data generator
```

**Layering rule**: routers handle HTTP + auth dependencies only; services own business rules and transactions; repositories own SQL. Evaluation metrics are pure, synchronous functions with no DB or network access (except the judge, which receives a provider adapter by injection), which makes them trivially unit-testable.

## 4. Request lifecycle

1. `RequestContextMiddleware` assigns `X-Request-ID`, times the request, emits a structured JSON log line and a Prometheus histogram sample.
2. `RateLimitMiddleware` applies a sliding-window limit keyed by client IP + route class (auth endpoints are stricter). Redis-backed when available, in-memory otherwise.
3. Authentication dependency resolves either:
   - **Session cookie** (`llminsight_session`, HttpOnly, SameSite=Lax) → server-side `sessions` row (token stored as SHA-256 hash). Mutating requests must carry `X-CSRF-Token` equal to the session's CSRF token (double-submit).
   - **Bearer API key** (`lli_…`) → `api_keys` row (hash lookup) bound to exactly one project; scopes restrict it to ingestion/read.
4. `ProjectContext` dependency reads `X-Project-ID` (or the API key's project), loads org + project membership and asserts the requested permission (see SECURITY.md for the matrix).
5. Service executes, writes an audit log entry for state-changing actions, and returns Pydantic schemas. Errors are raised as `AppError` subclasses and rendered as `{ "error": { code, message, details, request_id } }`.

## 5. Tracing pipeline

```
SDK batch / REST / OTLP-JSON
   → schema validation (Pydantic)
   → redaction (project policy: emails, keys, cards, phones, custom regex)
   → cost estimation (versioned pricing lookup at span start_time)
   → upsert trace by (project_id, trace_identifier)   ← idempotent
   → upsert spans by (trace_id, span_identifier)      ← idempotent
   → recompute trace rollups (tokens, cost, span/error counts, primary model)
```

Traces can arrive in several batches (the SDK flushes spans as they finish); upserting by external identifier makes retries and partial delivery safe. Listing queries never load `input`/`output` payload columns (`deferred` loading).

OTLP: `POST /api/v1/otel/v1/traces` accepts OTLP/HTTP **JSON**. `gen_ai.*` semantic-convention attributes map to model/token fields; `llminsight.*` attributes map to span type etc.; all other attributes are preserved under `metadata.otel_attributes`.

## 6. Provider abstraction

```python
class ProviderAdapter(Protocol):
    async def generate(req: GenerationRequest) -> GenerationResult
    async def generate_stream(req) -> AsyncIterator[StreamChunk]
    async def list_models() -> list[ModelInfo]
    async def health_check() -> HealthResult
```

`GenerationResult` is the normalized structure (text, usage, finish reason, latency, TTFT, `raw` provider metadata). Adapters exist for OpenAI, Anthropic, Gemini, Ollama, OpenAI-compatible endpoints and Mock. Adapters use `httpx` directly (no vendor SDKs), apply per-connection timeouts and exponential-backoff retries on retryable errors (429/5xx/network), and translate failures into a typed `ProviderError` hierarchy (`auth`, `rate_limit`, `timeout`, `bad_request`, `unavailable`). Credentials are decrypted only inside `ProviderService.build_adapter()`.

## 7. Evaluation engine

```
EvaluationRun (configuration snapshot)
   variants = prompt_versions × models
   items    = dataset_records × variants
   for each item (bounded concurrency, idempotent by (run, record, variant)):
       render prompt → adapter.generate() → metrics.evaluate() → persist result
   summarize → regression check vs. baseline → alerts
```

* Reproducibility: the run stores the dataset version id, prompt version ids, full model configuration, evaluator name+version for each metric, the seed, and the platform version.
* Recovery: results are committed per item, so a crash leaves partial results; re-enqueueing a run skips items that already have a result row (`resume`). Cancellation is cooperative (checked between items).
* Metric families: correctness (exact match, normalized match, token F1, semantic similarity), relevance (answer relevance, context relevance), groundedness (faithfulness, unsupported claims, context utilization), retrieval (precision@k, recall@k, MRR, NDCG@k), structure (JSON validity, JSON schema, required keywords, regex), safety (PII exposure, prompt-injection, configurable blocklist), performance (latency, TTFT, tokens, throughput) and LLM-as-judge. All scores are normalized to **0–1**; the summary never averages different metrics together unless the run configuration supplies explicit weights.
* Semantic similarity is computed **offline** with a TF-IDF/character-n-gram cosine (documented as a lexical approximation); when a provider with embeddings is configured, embedding cosine can be selected instead.
* LLM-as-judge results store instructions, score, reasoning, judge model and timestamp, and are labelled as estimates in the UI. With the mock provider the judge is deterministic and labelled *simulated*.

## 8. Jobs

`JobQueue` interface with two implementations:

* `ArqQueue` — used when `JOB_BACKEND=arq` and Redis is reachable; the worker is `arq app.jobs.worker.WorkerSettings` (includes cron for alert sweeps).
* `InlineQueue` — `asyncio` tasks inside the API process plus a periodic alert-sweep loop. Used for zero-infrastructure local runs and tests.

Every job has a `jobs` row (status, attempts, progress, error) so progress is observable regardless of backend. Tasks are idempotent and safe to retry.

## 9. Analytics

Queries run directly on indexed `traces`/`spans` columns with time-bucketing (`date_trunc` on PostgreSQL, `strftime` on SQLite). Percentiles use `percentile_cont` on PostgreSQL and an exact in-process computation on SQLite. Costs are always labelled **estimated** and computed from the versioned `model_pricing` table, never from provider invoices.

## 10. Frontend

Next.js App Router, React 19, TypeScript, Tailwind v4, shadcn/ui-style components on Radix primitives, TanStack Query for server state, TanStack Table for grids, Recharts, Monaco, Motion, Lucide, Geist.

```
frontend/src/
  app/(marketing)/        landing page
  app/(auth)/             login, register, forgot/reset password, onboarding
  app/(app)/              authenticated shell (sidebar + topbar) and all product pages
  components/ui/          design-system primitives
  components/<feature>/   feature components (traces, prompts, evals, charts…)
  lib/api/                typed API client + query hooks per domain
  lib/                    formatting, stores (project/env/date-range), utils
```

All data is fetched from the backend; there are no hard-coded metrics. The `/api/*` path is rewritten to the backend, so session cookies are first-party and CSRF uses the double-submit header.

## 11. Observability of LLMInsight itself

* Structured JSON logs (request id, route, status, latency; secrets never logged).
* Prometheus metrics at `/metrics`.
* OpenTelemetry tracing of FastAPI when `OTEL_EXPORTER_OTLP_ENDPOINT` is set.

## 12. Scalability path

1. Move ingestion behind a queue (Redis stream) and a dedicated ingestion worker.
2. Hourly rollup tables / materialized views for analytics; ClickHouse for very high trace volume.
3. Separate evaluation workers with per-provider concurrency limits.
Each step is local to one module because modules only interact through services.
