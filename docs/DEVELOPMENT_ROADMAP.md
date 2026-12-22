# LLMInsight — Development roadmap

LLMInsight was built in nine phases. Each phase had to leave the product runnable end to end: migrations applied, tests green, UI states (loading, empty, error) in place. Nothing was left stubbed for later. This file lists what each phase delivered, how it was checked, and what is deliberately out of scope or planned next.

Status legend: ✅ done · 🔜 planned · 💭 considered, not committed

## Phase 1 — Foundation ✅

- Monorepo layout:
  - `backend/` (FastAPI, SQLAlchemy 2 async, Alembic)
  - `frontend/` (Next.js App Router, TypeScript, Tailwind)
  - `llminsight-sdk/`
- Dual infrastructure mode from day one:
  - PostgreSQL + Redis/ARQ when configured.
  - SQLite + an in-process job runner otherwise, so the project runs with no Docker and no services.
- Core plumbing:
  - typed settings
  - structured JSON logging with request ids
  - the error envelope
  - health and readiness probes
  - Prometheus metrics
  - optional OpenTelemetry export
- Design system: dark-first and light themes, Geist type, a violet accent, Radix primitives, and shared empty, loading and error components.

*Checked by:* app boots on both infra modes; `ruff`, `tsc` and `eslint` clean.

## Phase 2 — Auth, database, projects ✅

- Argon2id password hashing; HttpOnly cookie sessions with CSRF double-submit; password reset tokens (hashed, single use, expiring).
- Organizations → projects → environments, with org roles (owner / admin / member) and project roles (owner / developer / viewer).
- A single permission matrix (`core/permissions.py`), and a `ProjectContext` dependency on every project-scoped route. Other tenants' projects return 404.
- Project API keys: hashed, shown once, scoped (`ingest` / `read` / `prompts`), can expire, can be revoked.
- Audit log for every security-relevant change.

*Checked by:* `test_auth.py`, `test_authorization.py` (role matrix, cross-tenant access, API key scopes).

## Phase 3 — Providers and tracing ✅

- Provider adapters behind one interface: OpenAI, Anthropic, Gemini, Ollama, OpenAI-compatible, and a deterministic **mock**.
  - Errors are normalised (category, retryable, status).
  - Streaming with time-to-first-token.
  - Model discovery and connection tests.
- Provider credentials encrypted at rest (Fernet), never returned by the API.
- Versioned model pricing; cost is computed per span at the span's timestamp.
- Trace ingestion: REST single and batch, plus OTLP/HTTP JSON with GenAI semantic-convention mapping.
  - Idempotent upserts and span-tree reconstruction.
  - Self time and roll-ups.
  - Redaction before persistence.
- Trace explorer:
  - cursor pagination and facets
  - waterfall plus tree view and span detail
  - notes
  - CSV / JSONL export

*Checked by:* `test_tracing.py`, `test_providers.py`.

## Phase 4 — Prompts and datasets ✅

- Prompt registry with immutable versions, variables, model config, a single active version, version diff, and a Monaco editor.
- Playground: run any version against any connected provider, with streaming over SSE. Executions are recorded as traces.
- Datasets:
  - versioned records (input, expected output, context, metadata)
  - import (CSV / JSON / JSONL) with validation
  - export

## Phase 5 — Evaluation and experiments ✅

- Evaluation engine: a background job with bounded concurrency, per-item retries, cancel, and retry-failed.
- 21 built-in metrics:
  - reference-based
  - RAG
  - retrieval ranking
  - structure
  - safety
  - latency
- Also: LLM-as-judge, and `@custom_evaluator` plugins.
- Run summaries with mean, pass rate, p50 / p95 and histograms per variant. Runs against the mock provider are flagged `is_simulated` end to end.
- Experiments group runs. The compare view shows a metric matrix, deltas against a baseline, and record-level side-by-side output.
- Regression detection against a baseline run, using absolute and percentage thresholds.

*Checked by:* `test_metrics.py` (each metric's edge cases), `test_evaluation_flow.py` (dataset → run → results → regression).

## Phase 6 — Analytics, alerts, regression ✅

- Analytics over any window and filter set:
  - requests, latency percentiles, tokens, cost, quality trend, errors, model health, slow spans
  - downloadable report (Markdown / JSON / CSV)
- Percentiles are exact on both backends: `percentile_cont` on PostgreSQL, the same linear-interpolation definition on SQLite.
- Alert rules:
  - **traffic**: latency, error rate, cost, tokens
  - **provider**: provider availability
  - **run results**: evaluation score, regression
- Rule behaviour: cooldowns, auto-resolve, and an open → acknowledged → resolved lifecycle.
- Delivery channels: in-app notifications and webhooks (with an SSRF guard). Email was added in phase 9.
- Periodic jobs: alert sweep, retention sweep.

*Checked by:* `test_analytics_alerts.py`.

## Phase 7 — Python SDK ✅

- `@observe` covers sync, async, generator and async-generator functions. Context managers `trace()` / `span()` are also available.
- Integrations:
  - OpenAI (also covers OpenAI-compatible servers)
  - Anthropic
  - LangChain callback handler
  - FastAPI / ASGI middleware, with W3C `traceparent` propagation
- Non-blocking delivery:
  - background batching
  - retries with backoff
  - a bounded queue
  - an optional disk spool
  - flush on exit
- Never raises into user code.
- Sampling, content-capture switch, redaction hook.

*Checked by:* the SDK test suite (unit tests plus `-m live` against a real server), on Python 3.10 / 3.12 / 3.13 in CI.

## Phase 8 — Testing, security, polish ✅

- Settings UI covering profile, organization (members, invitations, audit logs), project, environments, providers, API keys, pricing, data and redaction, and notifications.
- Mobile navigation drawer, landing page, keyboard focus, `prefers-reduced-motion`.
- Hardening added in this phase:
  - request body size limit (413)
  - webhook SSRF guard
  - scheduled retention sweep
  - change-password failures no longer end the session
  - covering indexes for analytics (migration `0002`)
- Test suites:
  - backend pytest (SQLite and PostgreSQL)
  - frontend Vitest + Testing Library
  - Playwright end-to-end tests: auth, API-key ingest with redaction, playground, evaluation wizard, analytics and alerts
- GitHub Actions CI:
  - lint and type checks
  - every test suite
  - migration up / check / down / up on PostgreSQL
  - an e2e job against a production build
- Measured benchmarks (`benchmarks/`) and the documentation set in `docs/`.

## Phase 9 — Operations hardening ✅

This phase closed every gap the phase-8 build listed as "Next":

- **Mail transport** (`core/mailer.py`):
  - Backends: `console` (development), `smtp` (STARTTLS or implicit TLS), `disabled`, and `memory` for tests.
  - Password-reset links and invitations are emailed (`/register?email=…` prefills the invited address), and the email alert channel really sends.
  - Sends never block or fail the request.
  - Production refuses the console backend.
- **API key rotation**: `POST /projects/{id}/api-keys/{key_id}/rotate`.
  - The replacement keeps the old key's name, scopes and lifetime.
  - The old key keeps working for a configurable grace window, or is revoked immediately.
  - Rotations are audit-logged. Settings → API keys has a Rotate dialog.
- **Retention beyond traces**:
  - per-project `evaluation_retention_days` (baseline runs are always kept)
  - platform-wide `NOTIFICATION_RETENTION_DAYS` and `AUDIT_LOG_RETENTION_DAYS`
  - all in the same scheduled sweep
- **Regex time limits**: custom redaction patterns run on the `regex` engine with a per-string time budget.
  - A value that times out is withheld entirely (fail closed).
  - Catastrophic or empty-matching patterns are rejected when the policy is saved.
- **OTLP protobuf**: the OTLP endpoint accepts `application/x-protobuf` as well as JSON, gzip or uncompressed, with bounded decompression. Verified with the official OpenTelemetry Python exporter.
- **TypeScript SDK** (`llminsight-sdk-js/`), for Node.js 18+ with no runtime dependencies.
  - `observe` covers sync, async and generator functions. `trace` / `span`, `AsyncLocalStorage` context, deterministic sampling, redaction hook and batched retrying delivery are included.
  - It wraps OpenAI and Anthropic clients, streaming included.
- **SQLite analytics fix.** `slow_spans` and per-model health aggregate in SQL and fetch only the sorted values needed for exact percentiles: about 3× faster per request. Benchmarks were re-measured ([benchmarks/README.md](../benchmarks/README.md)): latency analytics p50 under concurrency 8 went from 45.5 s to 15.1 s.
- **Docs**: the root README, the frontend README and the benchmarks README were rewritten.

*Checked by:* `test_operations.py` (mail, rotation, retention, redaction timeouts, OTLP protobuf/gzip/bomb), the TypeScript SDK suite (unit tests plus a live test against a running API, also in the CI e2e job), and the existing suites.

## Next 🔜

| Item | Why |
|---|---|
| Rollup tables or a columnar store for analytics at scale | Analytics reads raw span rows. PostgreSQL aggregates in SQL; on SQLite, analytics stays the slowest endpoint group under concurrent load (see [benchmarks](../benchmarks/README.md)). |
| Mail provider APIs, bounce handling and a retry queue | SMTP sends are fire-and-forget: a failure is logged, not retried |
| Encryption key rotation for stored provider credentials | Changing `ENCRYPTION_KEY` requires re-entering provider keys |
| Browser / edge runtime support in the TypeScript SDK | It relies on Node's `AsyncLocalStorage` and `crypto` |
| LangChain.js and Vercel AI SDK integrations | Only the OpenAI and Anthropic clients are wrapped in TypeScript |

## Considered 💭

- SSO (OIDC / SAML) and MFA.
- Annotation queues for human review of traces.
- Building datasets from production traces (select traces → dataset records), with sampling rules.
- Online evaluation: score a sample of live traffic continuously.
- Multi-region and data-residency controls.
