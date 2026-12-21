# LLMInsight — Development roadmap

LLMInsight was built in eight phases. Each phase had to leave the product runnable end to end: migrations applied, tests green, UI states (loading, empty, error) in place. Nothing was left stubbed for later. This file lists what each phase delivered, how it was checked, and what is deliberately out of scope or planned next.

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
- Delivery channels: in-app notifications and webhooks (with an SSRF guard). Email deliveries are recorded but not sent (no mail transport).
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

## Next 🔜

These are the gaps the current build knows about. Each is also listed in [SECURITY.md](SECURITY.md) or [benchmarks/README.md](../benchmarks/README.md) where relevant.

| Item | Why |
|---|---|
| Mail transport (SMTP / provider API) for invitations, password reset and email alerts | Nothing is sent today. Invitations are accepted when the invited email signs up, reset tokens are returned in the API response only in development (`EXPOSE_RESET_TOKENS`), and email alert deliveries are recorded as skipped. |
| API key rotation (overlapping validity) | Keys can only be revoked and recreated |
| Retention for evaluation results, notifications and audit logs | The retention sweep covers traces and spans only |
| Columnar store or rollup tables for analytics at scale | Analytics reads raw span rows. On SQLite the latency and overview endpoints are the bottleneck under concurrent load (see benchmarks). PostgreSQL does the aggregation in SQL. |
| OTLP protobuf | Only OTLP/HTTP JSON is accepted |
| TypeScript SDK | The SDK is Python only. JS apps can use the OTLP endpoint. |
| Regex timeouts for custom redaction patterns | Custom patterns run with Python `re`, with no time limit |

## Considered 💭

- SSO (OIDC / SAML) and MFA.
- Annotation queues for human review of traces.
- Building datasets from production traces (select traces → dataset records), with sampling rules.
- Online evaluation: score a sample of live traffic continuously.
- Multi-region and data-residency controls.
