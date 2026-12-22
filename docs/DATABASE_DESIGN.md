# Database design

LLMInsight uses SQLAlchemy 2 models (`backend/app/models/`) with Alembic migrations (`backend/migrations/versions/`). The same schema runs on:

- **PostgreSQL 16** (recommended; production): migrations via `alembic upgrade head`.
- **SQLite** (zero-setup local development): tables are created at start-up.

CI runs the full test suite against both, and checks that the models and migrations agree (`alembic check`).

## Conventions

- **Primary keys** are UUIDs (`id`).
- **Timestamps** are stored in UTC (`UTCDateTime` type, timezone-aware in Python).
- **Tenant scope.** Every tenant-owned row carries `project_id` (or `organization_id`), with `ON DELETE CASCADE` from its owner. Deleting a project removes all its data in one statement.
- **Flexible data is JSON**: trace inputs and outputs, metadata, dataset records and metric details. It uses `JSONB` on PostgreSQL and `JSON` on SQLite.
- **Immutable versions.** Prompt versions, dataset versions and model-pricing versions are append-only. Anything that consumed a version (an evaluation run, a trace, a cost) keeps pointing at exactly what it used.
- **Secrets are never stored in plain text.** Passwords use Argon2id; session, API-key and reset tokens use SHA-256; provider credentials use Fernet encryption.

## Entity relationship diagram

```mermaid
erDiagram
    organizations ||--o{ organization_members : has
    organizations ||--o{ organization_invitations : has
    organizations ||--o{ projects : owns
    organizations ||--o{ audit_logs : records
    users ||--o{ organization_members : joins
    users ||--o{ project_members : joins
    users ||--o{ user_sessions : has
    users ||--o{ password_reset_tokens : has
    projects ||--o{ project_members : has
    projects ||--o{ environments : has
    projects ||--o{ api_keys : has
    projects ||--o{ provider_connections : has
    projects ||--o{ model_pricing : overrides
    projects ||--o{ traces : stores
    projects ||--o{ prompts : has
    projects ||--o{ datasets : has
    projects ||--o{ evaluation_runs : has
    projects ||--o{ experiments : has
    projects ||--o{ alert_rules : has
    traces ||--o{ spans : contains
    traces ||--o{ trace_notes : has
    spans ||--o{ spans : "parent of"
    prompts ||--o{ prompt_versions : versions
    prompts }o--|| prompt_versions : "active version"
    datasets ||--o{ dataset_versions : versions
    dataset_versions ||--o{ dataset_records : contains
    experiments ||--o{ evaluation_runs : groups
    evaluation_runs }o--|| dataset_versions : uses
    evaluation_runs }o--o| evaluation_runs : "baseline"
    evaluation_runs ||--o{ evaluation_results : produces
    evaluation_results }o--|| dataset_records : scores
    evaluation_results }o--o| traces : "execution trace"
    alert_rules ||--o{ alert_events : fires
    provider_connections ||--o{ models : discovers
```

## Tables

### Identity and tenancy

| Table | Purpose | Notable columns and constraints |
|---|---|---|
| `users` | Accounts | `email` (unique, indexed), `password_hash` (Argon2id), `preferences` JSON (theme, default project) |
| `user_sessions` | Web sessions | `token_hash` (SHA-256), `csrf_token`, `expires_at`, `revoked_at`, IP and user agent |
| `password_reset_tokens` | Single-use reset links | `token_hash`, `expires_at`, `used_at` |
| `organizations` | Tenant root | `name`, `slug` |
| `organization_members` | Organization roles | `role` ∈ owner/admin/member; unique (organization, user) |
| `organization_invitations` | Pending invites, applied on registration | `email`, `role`, optional `project_id` + `project_role` |
| `projects` | Isolation boundary for all observability data | `settings` JSON (redaction, retention, payload storage, notifications), `is_demo` |
| `project_members` | Project roles | `role` ∈ owner/developer/viewer |
| `environments` | Named environments (production, staging, …) | unique (project, name), `color` |
| `api_keys` | Machine credentials | `prefix` (display), `key_hash`, `scopes` JSON, `expires_at`, `revoked_at`, `last_used_at` |
| `audit_logs` | Security-relevant actions | `action`, `resource_type`/`resource_id`, `actor_id`/`actor_type` (user, api_key, system), `metadata` (never values or secrets); indexed by (organization, created_at) and (project, created_at) |

### Providers and pricing

| Table | Purpose | Notable columns |
|---|---|---|
| `provider_connections` | Per-project model provider configs | `provider` (openai, anthropic, gemini, ollama, openai_compatible, mock), `encrypted_credentials` (Fernet), `base_url`, `default_model`, timeout and retries, health `status`, `last_error`, `last_latency_ms` |
| `models` | Model catalog (built-in and discovered) | `provider`, `model_identifier`, `context_window`, `capabilities` |
| `model_pricing` | Versioned prices; `project_id` NULL = global default | `input_price_per_million`, `output_price_per_million`, `currency`, `effective_at`, `version`, `source`; lookup index (project, provider, model, effective_at) |

Cost is resolved when a span is ingested. The price used is the latest project-specific row with `effective_at ≤ span.start_time`, falling back to the global row. The span stores `estimated_cost` and the `pricing_id` it used, so later price changes never rewrite history.

### Tracing

| Table | Purpose | Notable columns |
|---|---|---|
| `traces` | One request or conversation turn | `trace_identifier` (client-supplied, unique per project), `name`, session/user/request ids, `environment`, `status`, `start_time`, `end_time`, `duration_ms`, `input`/`output` JSON, token and cost roll-ups, `primary_model`, `primary_provider`, `span_count`, `error_count`, `tags`, `metadata`, `prompt_version_id`, `source` (sdk/otel/playground/evaluation), `is_demo` |
| `spans` | Steps inside a trace (tree via `parent_span_id`) | `type` (agent, llm, retrieval, tool, embedding, database, custom), timing, `time_to_first_token_ms`, `provider`, `model_identifier`, tokens, `estimated_cost`, `pricing_id`, `input`/`output`/`metadata` JSON, `status`, `error` JSON |
| `trace_notes` | Human annotations on a trace | `body`, `author_id` |

**Ingestion is idempotent.** Re-sending a trace with the same `trace_identifier` merges spans by `(trace_id, span_identifier)`. Roll-ups (duration, tokens, cost, error count, primary model) are recomputed, so SDK retries and partial flushes are safe.

### Prompts, datasets, evaluations

| Table | Purpose | Notable columns |
|---|---|---|
| `prompts` | Named prompt, unique per project | `name`, `tags`, `active_version_id` |
| `prompt_versions` | Immutable versions | `version_number`, `messages` JSON (`{{variable}}` templates), `variables`, `model_configuration` (provider, model, temperature, top_p, max_tokens, response format), `commit_message`, `content_hash` (identical versions are rejected) |
| `datasets` | Named dataset | `name`, `description`, `tags`, `latest_version_number` |
| `dataset_versions` | Immutable snapshots | `version_number`, `parent_version_id`, `record_count`/`valid_count`, `stats` (coverage of expected output, context, …), `source`, `notes` |
| `dataset_records` | Rows of a version | `index`, `record_key` (stable across versions), `input` JSON, `expected_output`, `reference_context`, `reference_answer`, `labels`, `metadata`, `is_valid` + `validation_errors` |
| `evaluation_runs` | One run of prompts × models over a dataset version | `configuration` (targets, prompts, metrics, judge, thresholds) stored verbatim for reproducibility, `status`, progress counters, `summary` (per-variant metric statistics), `regression` report, `baseline_run_id`, `experiment_id`, `is_simulated` |
| `evaluation_results` | One (record × variant) execution | `variant_key`, `rendered_messages`, `actual_output`, `metric_results` (per metric: 0–1 score, pass/fail, explanation, details), `weighted_score`, `execution_latency_ms`, `time_to_first_token_ms`, tokens, cost, `status`/`error_details`, `trace_id` |
| `experiments` | Groups of runs over time | `baseline_run_id`, configuration recipe |

### Alerts, jobs, notifications

| Table | Purpose | Notable columns |
|---|---|---|
| `alert_rules` | Threshold rules | `metric` (latency percentiles, error rate, cost, evaluation scores, regressions, provider availability, …), `operator`, `threshold`, `window_minutes`, `severity`, `cooldown_minutes`, `enabled`, `configuration` JSON (filters such as environment, model, provider, experiment; `min_requests`; channels; auto-resolve), `last_observed_value` |
| `alert_events` | Incidents | `status` (open, acknowledged, resolved), `severity`, `observed_value`, `message`, `context` JSON; indexed by (project, status) and (rule, triggered_at) |
| `jobs` | Background job ledger (inline queue or ARQ) | `type`, `payload`, `status`, `progress`, `result`, `attempts`/`max_attempts`, `error`, timestamps; interrupted jobs are recovered on start-up |
| `notifications` | In-app inbox | `user_id`, `kind`, `title`, `body`, `link`, `read_at` |

## Indexing strategy

Most queries are "one project, one time window". The indexes follow that shape.

| Index | Serves |
|---|---|
| `ix_traces_analytics` (project_id, start_time, status, duration_ms, environment, primary_model, primary_provider, input_tokens, output_tokens, estimated_cost, session_id, is_demo) | Newest-first trace list and every window aggregate. It is **covering**: analytics never read the payload-heavy table rows. Added in migration `0002`. |
| `ix_spans_analytics` (project_id, start_time, type, name, duration_ms, status, model_identifier, provider, time_to_first_token_ms, input_tokens, output_tokens, estimated_cost) | Model-health and slow-span analytics; covering, also from `0002` |
| `ix_traces_project_status_start`, `ix_traces_project_env_start`, `ix_traces_project_model` | Filtered trace lists (status, environment, model facets) |
| `ix_traces_session`, `ix_traces_request` | Look-ups by session id and request id |
| `uq_trace_identifier`, `uq_span_identifier` | Idempotent ingestion |
| `ix_spans_trace` | Loading a trace's span tree |
| `ix_eval_results_run_status`, `ix_eval_runs_project_created` | Result pages, run lists |
| `ix_alert_events_project_status` | Open-incident counts |

The covering indexes were added after profiling. See [benchmarks](../benchmarks/README.md) for the before and after numbers.

**Percentiles.** On PostgreSQL, latency percentiles use `percentile_cont` in SQL. On SQLite, the same linear-interpolation definition runs in Python over a single covering-index scan, so both databases return identical values (verified in tests).

## Migrations

```bash
cd backend
alembic upgrade head        # apply
alembic check               # verify models == migrations (CI)
alembic downgrade -1        # step back
alembic revision --autogenerate -m "describe change"
```

- `0001` creates the initial schema, including the circular `prompts.active_version_id` ↔ `prompt_versions.prompt_id` foreign keys, added after both tables exist.
- `0002` replaces the plain (project_id, start_time) indexes on `traces` and `spans` with covering analytics indexes.

## Retention and deletion

An hourly sweep, `retention.sweep`, applies every retention policy:

| Data | Window | Notes |
|---|---|---|
| Traces | `projects.settings.retention_days` (default 30) | Spans and notes cascade. |
| Evaluation runs | `projects.settings.evaluation_retention_days` (unset = forever) | Only finished runs (`completed`, `failed`, `cancelled`). Results are deleted first, then the runs. Runs referenced as `baseline_run_id` by an experiment or another run are kept. |
| Notifications | `NOTIFICATION_RETENTION_DAYS` (default 90, 0 = forever) | Platform-wide, by `created_at`. |
| Audit logs | `AUDIT_LOG_RETENTION_DAYS` (default 365, 0 = forever) | Platform-wide, by `created_at`. |

No schema change was needed: the project-level windows live in `projects.settings`, and the platform-wide windows are settings. API key rotation also reuses existing columns: the old key's `expires_at` is shortened to the grace window, or `revoked_at` is set.
- Deleting a project, dataset, prompt or run cascades to everything it owns.
- Synthetic demo data is marked `is_demo=true` on projects and traces and tagged `demo`. `python -m app.seed --reset` removes it.
