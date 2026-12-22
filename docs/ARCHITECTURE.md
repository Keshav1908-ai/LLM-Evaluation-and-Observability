# LLMInsight — Architecture

## 1. Goals and constraints

| Constraint | Consequence |
|---|---|
| Local-first, Docker optional | Backend runs on PostgreSQL + Redis in production config, but falls back to SQLite + an in-process job runner when neither is available. The same code paths are used in both modes. |
| Works without paid API keys | Every provider path has a deterministic **mock** adapter; evaluations run against the mock are flagged `is_simulated=true` end to end (DB → API → UI badge). |
| Modular monolith | One deployable FastAPI process + one worker process. Domains are isolated packages that communicate through service interfaces, so tracing ingestion, evaluation workers or analytics can be split out later. |
| Tenant isolation is non-negotiable | Every project-scoped query goes through a `ProjectContext` dependency that has already verified membership and permission; repositories always filter by `project_id`. |

## 2. System overview

```mermaid
flowchart LR
    subgraph Clients
        B["Browser"]
        SDK["Python SDK<br/>@observe · OpenAI/Anthropic/LangChain/FastAPI"]
        TSSDK["TypeScript SDK<br/>observe · OpenAI/Anthropic"]
        OT["Any OpenTelemetry exporter<br/>(OTLP/HTTP protobuf or JSON)"]
    end

    subgraph Web["Next.js :3000"]
        UI["App Router UI<br/>TanStack Query · Recharts · Monaco"]
        RW["/api/* rewrite<br/>(same-origin cookies)"]
    end

    subgraph API["FastAPI :8000"]
        MW["Middleware<br/>request id · body limit · rate limit · metrics"]
        AUTH["Auth deps<br/>session+CSRF or Bearer key → ProjectContext"]
        MOD["Domain modules<br/>tracing · prompts · datasets · evaluations<br/>experiments · analytics · alerts · settings"]
        PA["Provider adapters<br/>OpenAI · Anthropic · Gemini · Ollama<br/>OpenAI-compatible · Mock"]
    end

    subgraph Jobs["Job runner"]
        Q["ARQ worker (Redis)<br/>or in-process InlineQueue"]
        EV["Evaluation engine<br/>21 metrics + LLM judge"]
        SW["Periodic sweeps<br/>alerts · retention<br/>(traces, eval runs, notifications, audit)"]
    end

    DB[("PostgreSQL 16<br/>or SQLite (dev)")]
    R[("Redis (optional)<br/>queue + rate limits")]
    LLM["LLM provider APIs"]
    HOOK["Webhook endpoints"]
    SMTP["SMTP server (optional)"]

    B --> UI --> RW --> MW
    SDK -- "Bearer lli_…" --> MW
    TSSDK -- "Bearer lli_…" --> MW
    OT -- "Bearer lli_…" --> MW
    MW --> AUTH --> MOD
    MOD --> DB
    MOD --> PA --> LLM
    MOD -- enqueue --> Q
    Q --- R
    MW -. limits .- R
    Q --> EV --> PA
    EV --> DB
    Q --> SW --> DB
    SW --> HOOK
    SW --> SMTP
    MOD -- "reset links · invitations" --> SMTP
```

The same code runs in both infrastructure modes:

| | Development default | Production-like |
|---|---|---|
| Database | SQLite (`create_all` on start) | PostgreSQL 16 (Alembic migrations) |
| Jobs | `InlineQueue`: asyncio tasks inside the API process | `ArqQueue` + `arq app.jobs.worker.WorkerSettings` |
| Rate limiting | in-memory, per process | Redis, shared across processes |
| Start-up | `uvicorn app.main:app` | API + worker processes, `docker compose up` for PG/Redis |

## 3. Backend layout

```
backend/app/
  main.py                 app factory, middleware, router registration, /health, /metrics
  core/                   config, database, security (Argon2, tokens), crypto (Fernet), errors,
                          logging, pagination, rate_limit, body_limit, redaction, telemetry, audit,
                          mailer (disabled | console | smtp | memory),
                          permissions (RBAC matrix), deps (auth + ProjectContext)
  models/                 SQLAlchemy 2 models, one module per domain
  modules/<domain>/       router.py · service.py · schemas.py (tracing also has repository.py)
     auth, organizations, projects, providers, tracing (+ otel.py, ingestion.py),
     prompts, datasets, evaluations, experiments, analytics, alerts (+ channels.py),
     notifications, search, jobs
  integrations/providers/ base.py + openai, anthropic, gemini, ollama, mock adapters + registry
                          (openai_compatible reuses the OpenAI adapter with a custom base URL)
  evaluation/             metrics/ (pure functions), registry, engine, judge, summary,
                          custom_evaluators
  jobs/                   queue abstraction (ARQ | inline), task functions, ARQ worker
  seed/                   deterministic demo-data generator (python -m app.seed)
migrations/               Alembic: 0001 initial schema, 0002 analytics covering indexes
```

**Layering rule**: routers handle HTTP and auth dependencies only; services own business rules, transactions and SQL (the trace list/detail queries live in `tracing/repository.py` because they are shared by several routes). Evaluation metrics are pure, synchronous functions with no DB or network access (except the judge, which receives a provider adapter by injection), which makes them trivially unit-testable.

## 4. Request lifecycle

1. `RequestContextMiddleware` assigns `X-Request-ID`, times the request, emits a structured JSON log line and a Prometheus histogram sample.
2. `BodySizeLimitMiddleware` (pure ASGI) rejects bodies over `MAX_REQUEST_BODY_BYTES` with 413 — by `Content-Length` up front, or while streaming when the length is unknown — before anything is parsed.
3. `RateLimitMiddleware` applies a per-minute limit keyed by route class (auth / ingest / default), client IP and, for API-key callers, the key prefix. Redis-backed when available, in-memory otherwise.
4. Authentication dependency resolves either:
   - **Session cookie** (`llminsight_session`, HttpOnly, SameSite=Lax) → server-side `sessions` row (token stored as SHA-256 hash). Mutating requests must carry `X-CSRF-Token` equal to the session's CSRF token (double-submit).
   - **Bearer API key** (`lli_…`) → `api_keys` row (hash lookup) bound to exactly one project; scopes restrict it to ingestion/read.
5. `ProjectContext` dependency reads `X-Project-ID` (or the API key's project), loads org + project membership and asserts the requested permission (see SECURITY.md for the matrix).
6. Service executes, writes an audit log entry for state-changing actions, and returns Pydantic schemas. Errors are raised as `AppError` subclasses and rendered as `{ "error": { code, message, details, request_id } }`.

## 5. Tracing pipeline

```
SDK batch / REST / OTLP-JSON
   → schema validation (Pydantic)
   → redaction (project policy: emails, keys, cards, phones, custom regex with a per-string time budget)
   → cost estimation (versioned pricing lookup at span start_time)
   → upsert trace by (project_id, trace_identifier)   ← idempotent
   → upsert spans by (trace_id, span_identifier)      ← idempotent
   → recompute trace rollups (tokens, cost, span/error counts, primary model)
```

Traces can arrive in several batches (the SDK flushes spans as they finish); upserting by external identifier makes retries and partial delivery safe. Listing queries never load `input`/`output` payload columns (`deferred` loading).

OTLP: `POST /api/v1/otel/v1/traces` accepts OTLP/HTTP **protobuf** (decoded with `opentelemetry-proto` into the OTLP JSON shape, ids rendered as hex) and **JSON**, either optionally gzip-compressed. Decompression is bounded by `MAX_REQUEST_BODY_BYTES`. `gen_ai.*` semantic-convention attributes map to model/token fields; `llminsight.*` attributes map to span type etc.; all other attributes are preserved under `metadata.otel_attributes`.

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
  app/page.tsx            landing page
  app/(auth)/             login, register, forgot/reset password, onboarding
  app/(app)/              authenticated shell (sidebar + topbar) and all product pages
  components/ui/          design-system primitives
  components/<feature>/   feature components (traces, prompts, evals, charts…)
  lib/api/                typed API client + query hooks per domain
  lib/                    formatting, stores (project/env/date-range), utils
```

All data is fetched from the backend; there are no hard-coded metrics. The `/api/*` path is rewritten to the backend, so session cookies are first-party and CSRF uses the double-submit header.

## 11. Outbound email

`core/mailer.py` defines one `Mailer` interface with four backends:

| Backend | Behaviour |
|---|---|
| `console` | Development default. Writes messages to the log. |
| `smtp` | stdlib `smtplib` in a worker thread, so the event loop never blocks. STARTTLS or implicit TLS. |
| `disabled` | Sends nothing. |
| `memory` | Keeps messages in an outbox (tests). |

Request handlers use `send_in_background`, so a slow or failing mail server never fails or delays the request. For password resets this also means response time doesn't reveal whether the account exists. The email alert channel awaits the send and records the result in the alert event's `deliveries`. Production refuses `console`.

## 12. Observability of LLMInsight itself

* Structured JSON logs (request id, route, status, latency; secrets never logged).
* Prometheus metrics at `/metrics`.
* OpenTelemetry tracing of FastAPI when `OTEL_EXPORTER_OTLP_ENDPOINT` is set.

## 13. Scalability path

1. Move ingestion behind a queue (Redis stream) and a dedicated ingestion worker.
2. Hourly rollup tables / materialized views for analytics; ClickHouse for very high trace volume.
3. Separate evaluation workers with per-provider concurrency limits.
Each step is local to one module because modules only interact through services.
