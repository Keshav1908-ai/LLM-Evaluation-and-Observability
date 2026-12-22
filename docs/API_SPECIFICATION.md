# LLMInsight — API specification

The backend is a FastAPI app. All product endpoints live under **`/api/v1`**. The machine-readable contract is generated from the code and served by the running backend:

- Swagger UI: `http://127.0.0.1:8000/docs`
- ReDoc: `http://127.0.0.1:8000/redoc`
- OpenAPI JSON: `http://127.0.0.1:8000/openapi.json`

This document covers the conventions that OpenAPI does not express well: authentication, project scoping, errors, pagination, limits and the ingestion formats. It ends with the full endpoint list: 128 operations, generated from `openapi.json`.

## 1. Authentication

The API accepts two kinds of credential. A request never needs both.

| Credential | Used by | How it is sent | Scoped to |
|---|---|---|---|
| **Session cookie** | The web app | `llminsight_session` HttpOnly cookie, set by `POST /auth/login` or `/auth/register` | The user. The project is chosen per request with `X-Project-ID`. |
| **Project API key** (`lli_…`) | SDK, OTLP exporters, CI scripts | `Authorization: Bearer lli_…` | The single project the key was created in. `X-Project-ID` is ignored. |

### Cookie sessions and CSRF

Login sets two cookies:

- `llminsight_session`: HttpOnly, `SameSite=Lax`, and `Secure` when `COOKIE_SECURE=true`. It holds an opaque random token. Only its SHA-256 hash is stored server-side.
- `llminsight_csrf`: readable by JavaScript.

Every state-changing request (`POST`, `PUT`, `PATCH`, `DELETE`) made with a session cookie must echo the CSRF cookie in the **`X-CSRF-Token`** header. If it is missing or does not match, the server returns `403 csrf_failed`. Bearer-key requests skip the CSRF check because no ambient credential is involved.

```bash
# log in and keep cookies
curl -c jar -H 'content-type: application/json' \
     -d '{"email":"demo@llminsight.dev","password":"Demo-Password-2026!"}' \
     http://127.0.0.1:8000/api/v1/auth/login

# read the CSRF cookie, then send it back on writes
CSRF=$(awk '/llminsight_csrf/ {print $7}' jar)
curl -b jar -H "X-CSRF-Token: $CSRF" -H "X-Project-ID: <project-uuid>" \
     -H 'content-type: application/json' -d '{"name":"staging","color":"amber"}' \
     http://127.0.0.1:8000/api/v1/projects/<project-uuid>/environments
```

### API keys and scopes

Keys are created in **Settings → API keys** or with `POST /projects/{id}/api-keys`. The full key is returned **once**; after that only its prefix is shown. Keys can carry an expiry date and are revoked with `DELETE`.

To rotate a key without downtime, call `POST /projects/{id}/api-keys/{key_id}/rotate` with `{"grace_hours": 24}`. The response is the new key (shown once) plus `replaced`, the old key with its shortened `expires_at`. `grace_hours: 0` revokes the old key immediately.

| Scope | Grants |
|---|---|
| `ingest` | `traces:write`: `POST /traces`, `/traces/batch`, `/otel/v1/traces` |
| `read` | `project:read`: every `GET` on project data |
| `prompts` | `prompts:execute` + `project:read`: fetch and run prompt versions |

## 2. Project scoping and authorization

Every project-scoped endpoint resolves a **project context** before the handler runs:

1. Find the project: from the API key, or from the `X-Project-ID` header for sessions. If neither is present, the server returns `404 project_required`.
2. Check the caller is a member. A project the caller cannot see returns **404, not 403**, so project IDs cannot be probed.
3. Check the operation's permission against the caller's role. If it fails, the server returns `403 forbidden`.

Every repository query filters on `project_id` again.

| Permission | Viewer | Developer | Owner / org admin |
|---|:-:|:-:|:-:|
| `project:read` | ✓ | ✓ | ✓ |
| `traces:write`, `prompts:write`, `prompts:execute`, `datasets:write`, `evals:run`, `experiments:write`, `alerts:ack` | | ✓ | ✓ |
| `traces:delete`, `datasets:delete`, `alerts:write`, `providers:manage`, `api_keys:manage`, `pricing:manage`, `members:manage`, `project:manage`, `audit:read` | | | ✓ |

Organization **owners** and **admins** act as project owners on every project in their organization. The matrix lives in `backend/app/core/permissions.py`, and `backend/tests/test_authorization.py` checks it.

## 3. Errors

Every error uses the same envelope:

```json
{
  "error": {
    "code": "validation_error",
    "message": "Request validation failed",
    "details": [{"loc": ["body", "spans", 0, "start_time"], "msg": "Field required", "type": "missing"}],
    "request_id": "6f1c0e3b9a1d4c52"
  }
}
```

| Status | `code` (typical) | Meaning |
|---|---|---|
| 400 | `bad_request` | Well-formed but unusable request |
| 401 | `unauthenticated` | No or expired session; invalid, revoked or expired API key |
| 403 | `forbidden`, `csrf_failed` | Authenticated but not allowed, or CSRF header missing |
| 404 | `not_found`, `project_required` | Missing, or outside the caller's tenancy |
| 409 | `conflict` | Duplicate name or slug, or an invalid state transition (e.g. cancelling a finished run) |
| 413 | `payload_too_large` | Request body above `MAX_REQUEST_BODY_BYTES` (default 25 MiB) |
| 422 | `validation_error`, `invalid_current_password`, … | Schema or business validation failed; `details[].loc` points at the field |
| 429 | `rate_limited` | See §5; response carries `Retry-After` |
| 503 | `service_unavailable` | A required dependency is unavailable |

Every response carries an **`X-Request-ID`** header. The same id appears in `error.request_id` and in the server's structured JSON log line, so a failed request can be matched to its log entry.

## 4. Pagination, filtering, time windows

- **Cursor pagination** (traces): `?limit=50&cursor=<opaque>`. The response is `{items, next_cursor, has_more, total}`. `total` is computed only on the first page (`include_total=true`). Cursors encode the sort key plus the row id, so pages stay stable while new traces arrive.
- **Offset pagination** (prompts, datasets, evaluations, audit logs, …): `?page=1&page_size=25` (max 200). The response is `{items, total, page, page_size}`.
- **Time windows** (traces, analytics): `range=1h|24h|7d|30d|90d`, or explicit `start` / `end` ISO-8601 timestamps. Analytics defaults to `24h`.
- **Multi-value filters** repeat the parameter: `?status=error&environment=production&environment=staging&model=gpt-4o-mini`.
- **Trace references**: `/traces/{trace_ref}` accepts either the internal UUID or the client-supplied `trace_id`.

## 5. Rate limits and request limits

Per client IP, with API-key callers in their own bucket. Redis-backed when `REDIS_URL` is reachable, otherwise in-memory and per process.

| Route class | Default limit | Setting |
|---|---|---|
| Auth (every `POST /api/v1/auth/*`) | 20 / min | `RATE_LIMIT_AUTH_PER_MINUTE` |
| Ingestion (`/traces`, `/traces/batch`, `/otel/…`) | 3000 / min | `RATE_LIMIT_INGEST_PER_MINUTE` |
| Everything else | 600 / min | `RATE_LIMIT_DEFAULT_PER_MINUTE` |

Other limits:

- Request body: at most 25 MiB (`MAX_REQUEST_BODY_BYTES`). Larger bodies get a 413, enforced before the body is parsed.
- Batch ingest: at most 500 traces per call (`MAX_INGEST_BATCH`); each trace can hold at most 2000 spans.

## 6. Trace ingestion

`POST /api/v1/traces` takes one trace; `POST /api/v1/traces/batch` takes `{"traces": [...]}`. Both are idempotent on `trace_id`: re-sending a trace updates it and upserts its spans by `span_id` instead of duplicating them, so SDK retries (and late-arriving child spans) are safe.

```json
{
  "trace_id": "support-7f3a",
  "name": "support-answer",
  "environment": "production",
  "session_id": "sess-42",
  "user_id": "user-123",
  "tags": ["support", "rag"],
  "input": {"question": "How do I rotate my API key?"},
  "output": {"answer": "Open Settings → API keys …"},
  "metadata": {"app_version": "1.4.2"},
  "spans": [
    {"span_id": "root", "name": "support-answer", "type": "agent",
     "start_time": "2026-12-21T10:00:00.000Z", "end_time": "2026-12-21T10:00:01.840Z"},
    {"span_id": "ret", "parent_span_id": "root", "name": "vector-search", "type": "retrieval",
     "start_time": "2026-12-21T10:00:00.010Z", "end_time": "2026-12-21T10:00:00.190Z",
     "output": [{"id": "doc-7", "score": 0.83}]},
    {"span_id": "gen", "parent_span_id": "root", "name": "generate", "type": "llm",
     "provider": "openai", "model": "gpt-4o-mini",
     "start_time": "2026-12-21T10:00:00.200Z", "end_time": "2026-12-21T10:00:01.800Z",
     "time_to_first_token_ms": 240, "input_tokens": 812, "output_tokens": 96,
     "input": [{"role": "user", "content": "…"}], "output": "Open Settings → API keys …"}
  ]
}
```

Response: `{"accepted_traces": 1, "accepted_spans": 3, "trace_ids": ["support-7f3a"], "redactions": 0}`

The server does the following on ingest:

- Builds the span tree.
- Computes durations, self time and nesting level.
- Derives trace status, tokens and primary model from the spans.
- Prices every LLM span from the project's pricing history at the span's timestamp.
- Applies the project's redaction rules to inputs, outputs and metadata **before anything is written**.
- Drops payloads entirely when `store_payloads` is off.

Span `type` is one of `llm`, `retrieval`, `tool`, `agent`, `embedding`, `database` or `custom`. `status` is `ok`, `error` or `running`. An `error` object (`type`, `message`, `category`, `stack`) forces `status=error`.

### OpenTelemetry

`POST /api/v1/otel/v1/traces` accepts OTLP/HTTP in either encoding: **protobuf** (`Content-Type: application/x-protobuf`, the default for most exporters) or **JSON** (`application/json`). Bodies may be gzip-compressed (`Content-Encoding: gzip`). Decompressed size is capped at `MAX_REQUEST_BODY_BYTES` (413 above it). GenAI semantic-convention attributes (`gen_ai.system`, `gen_ai.request.model`, `gen_ai.usage.input_tokens`, …) are mapped onto the native span fields. Point any OTel exporter at it with the API key as a bearer header:

```bash
OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://127.0.0.1:8000/api/v1/otel/v1/traces
OTEL_EXPORTER_OTLP_TRACES_PROTOCOL=http/protobuf   # or http/json
OTEL_EXPORTER_OTLP_COMPRESSION=gzip                # optional
OTEL_EXPORTER_OTLP_HEADERS="Authorization=Bearer lli_..."
```

## 7. Evaluations

`POST /api/v1/evaluations` queues a run and returns immediately with `status: "queued"`. Poll `GET /evaluations/{id}/progress`, or read the results as they arrive.

```json
{
  "name": "support-answer v3 vs v4",
  "dataset_id": "…", "dataset_version": 2,
  "prompt_version_ids": ["…v3", "…v4"],
  "targets": [{"provider_connection_id": "…", "model": "gpt-4o-mini", "temperature": 0}],
  "metrics": [
    {"name": "semantic_similarity", "threshold": 0.7},
    {"name": "faithfulness"},
    {"name": "json_valid"},
    {"name": "latency_budget", "params": {"budget_ms": 2000}}
  ],
  "judge": {"provider_connection_id": "…", "criteria": "Is the answer correct and grounded in the context?"},
  "concurrency": 4,
  "baseline_run_id": "…",
  "regression": {"absolute": 0.05, "percentage": 10}
}
```

Each prompt version is run against each target, which gives the run's variants. A run is limited to 6 prompt versions, 6 targets and 30 metrics.

Built-in metrics (`GET /metrics` returns the catalog with parameters):

- Reference-based: `exact_match`, `token_f1`, `semantic_similarity`, `contains_reference`, `regex_match`, `required_keywords`.
- RAG: `answer_relevance`, `context_relevance`, `context_utilization`, `faithfulness`, `unsupported_claims`.
- Retrieval ranking: `precision_at_k`, `recall_at_k`, `mrr`, `ndcg_at_k`.
- Structure: `json_valid`, `json_schema`.
- Safety: `pii_exposure`, `prompt_injection`, `harmful_content`.
- Operations: `latency_budget`.

On top of these there is an optional LLM-as-judge, plus any `@custom_evaluator` registered through `CUSTOM_EVALUATOR_MODULES`.

Runs against the mock provider are marked `is_simulated: true` everywhere they appear.

## 8. Streaming prompt execution

`POST /api/v1/prompts/{ref}/execute/stream` returns `text/event-stream` with these events:

```
event: delta
data: {"text": "Open Settings"}

event: done
data: {"latency_ms": 812, "time_to_first_token_ms": 240, "input_tokens": 120, "output_tokens": 40, "model": "gpt-4o-mini", "provider": "openai", "simulated": false}
```

A provider failure ends the stream with `event: error` and a structured payload (`category`, `message`, `provider`, `status_code`, `retryable`). The non-streaming `POST /prompts/{ref}/execute` records the call as a trace unless `record_trace: false` is sent.

## 9. Alerts

Alert rules (`POST /alerts`) watch one of these metrics:

- Traffic: `latency_p95`, `latency_avg`, `error_rate`, `cost`, `tokens`, measured over `window_minutes`.
- Provider: `provider_availability`.
- Run results: `eval_score`, `regression`. These are checked whenever an evaluation run completes.

Each rule has an operator (`gt|gte|lt|lte`), a threshold, a severity and a cooldown. Optional filters (`environment`, `model`, `min_requests`, …) and delivery channels (`in_app`, `webhook`, `email`) live in `configuration`.

Events move `open → acknowledged → resolved`; `auto_resolve` resolves an event once the condition clears. Webhook destinations must be `http(s)` URLs. Private, loopback and link-local addresses are refused unless `WEBHOOK_ALLOW_PRIVATE_NETWORKS=true`.

## 10. Operational endpoints (no auth)

| Path | Purpose |
|---|---|
| `GET /health` | Liveness: `{"status":"ok"}` |
| `GET /health/ready` | Readiness: `{"status": "ready" or "degraded", "checks": {"database": …, "queue": …}}` (always HTTP 200; inspect `status`) |
| `GET /metrics` | Prometheus exposition: `llminsight_http_request_duration_seconds` (per method / route template / status), `llminsight_ingested_spans_total{source}`, `llminsight_evaluation_items_total{status}`. Not in OpenAPI. |

## 11. Endpoint reference

Generated from `openapi.json` (128 operations). Paths are relative to the backend origin. For request and response bodies, see `/docs`.

### Authentication & account



| Method | Path | Operation |

|---|---|---|

| `POST` | `/api/v1/auth/register` | Register |

| `POST` | `/api/v1/auth/login` | Login |

| `POST` | `/api/v1/auth/logout` | Logout |

| `GET` | `/api/v1/auth/me` | Me |

| `PATCH` | `/api/v1/auth/me` | Update Me |

| `POST` | `/api/v1/auth/change-password` | Change Password |

| `POST` | `/api/v1/auth/forgot-password` | Forgot Password |

| `POST` | `/api/v1/auth/reset-password` | Reset Password |



### Organizations, members, audit



| Method | Path | Operation |

|---|---|---|

| `GET` | `/api/v1/organizations` | List Organizations |

| `POST` | `/api/v1/organizations` | Create Organization |

| `PATCH` | `/api/v1/organizations/{org_id}` | Update Organization |

| `GET` | `/api/v1/organizations/{org_id}/members` | List Members |

| `POST` | `/api/v1/organizations/{org_id}/members` | Invite Member |

| `PATCH` | `/api/v1/organizations/{org_id}/members/{user_id}` | Update Member Role |

| `DELETE` | `/api/v1/organizations/{org_id}/members/{user_id}` | Remove Member |

| `GET` | `/api/v1/organizations/{org_id}/invitations` | List Invitations |

| `DELETE` | `/api/v1/organizations/{org_id}/invitations/{invitation_id}` | Revoke Invitation |

| `GET` | `/api/v1/organizations/{org_id}/audit-logs` | Audit Logs |



### Projects, environments, settings, API keys



| Method | Path | Operation |

|---|---|---|

| `GET` | `/api/v1/projects` | List Projects |

| `POST` | `/api/v1/projects` | Create Project |

| `GET` | `/api/v1/projects/{project_id}` | Get Project |

| `PATCH` | `/api/v1/projects/{project_id}` | Update Project |

| `DELETE` | `/api/v1/projects/{project_id}` | Delete Project |

| `GET` | `/api/v1/projects/{project_id}/members` | List Project Members |

| `POST` | `/api/v1/projects/{project_id}/members` | Add Project Member |

| `PATCH` | `/api/v1/projects/{project_id}/members/{user_id}` | Update Project Member |

| `DELETE` | `/api/v1/projects/{project_id}/members/{user_id}` | Remove Project Member |

| `GET` | `/api/v1/projects/{project_id}/environments` | List Environments |

| `POST` | `/api/v1/projects/{project_id}/environments` | Create Environment |

| `DELETE` | `/api/v1/projects/{project_id}/environments/{env_id}` | Delete Environment |

| `GET` | `/api/v1/projects/{project_id}/settings` | Get Settings |

| `PUT` | `/api/v1/projects/{project_id}/settings` | Put Settings |

| `POST` | `/api/v1/projects/{project_id}/retention/run` | Run Retention |

| `GET` | `/api/v1/projects/{project_id}/api-keys` | List Api Keys |

| `POST` | `/api/v1/projects/{project_id}/api-keys` | Create Api Key |

| `DELETE` | `/api/v1/projects/{project_id}/api-keys/{key_id}` | Revoke Api Key |
| `POST` | `/api/v1/projects/{project_id}/api-keys/{key_id}/rotate` | Rotate Api Key |



### Providers & model pricing



| Method | Path | Operation |

|---|---|---|

| `GET` | `/api/v1/providers/catalog` | Provider Catalog |

| `GET` | `/api/v1/providers` | List Providers |

| `POST` | `/api/v1/providers` | Create Provider |

| `GET` | `/api/v1/providers/{provider_id}` | Get Provider |

| `PATCH` | `/api/v1/providers/{provider_id}` | Update Provider |

| `DELETE` | `/api/v1/providers/{provider_id}` | Delete Provider |

| `POST` | `/api/v1/providers/{provider_id}/test` | Test Provider |

| `GET` | `/api/v1/providers/{provider_id}/models` | Discover Models |

| `POST` | `/api/v1/providers/{provider_id}/generate` | Generate |

| `GET` | `/api/v1/models` | List Models |

| `GET` | `/api/v1/models/pricing` | Pricing History |

| `POST` | `/api/v1/models/pricing` | Add Pricing |



### Tracing



| Method | Path | Operation |

|---|---|---|

| `POST` | `/api/v1/traces` | Ingest Trace |

| `GET` | `/api/v1/traces` | List Traces |

| `POST` | `/api/v1/traces/batch` | Ingest Batch |

| `GET` | `/api/v1/traces/facets` | Trace Facets |

| `GET` | `/api/v1/traces/export` | Export Traces |

| `GET` | `/api/v1/traces/{trace_ref}` | Get Trace |

| `DELETE` | `/api/v1/traces/{trace_ref}` | Delete Trace |

| `GET` | `/api/v1/traces/{trace_ref}/spans` | Get Trace Spans |

| `GET` | `/api/v1/spans/{span_id}` | Get Span |

| `GET` | `/api/v1/traces/{trace_ref}/notes` | List Notes |

| `POST` | `/api/v1/traces/{trace_ref}/notes` | Add Note |



### OpenTelemetry



| Method | Path | Operation |

|---|---|---|

| `POST` | `/api/v1/otel/v1/traces` | Otlp Ingest |



### Prompts



| Method | Path | Operation |

|---|---|---|

| `GET` | `/api/v1/prompts` | List Prompts |

| `POST` | `/api/v1/prompts` | Create Prompt |

| `GET` | `/api/v1/prompts/{prompt_ref}` | Get Prompt |

| `PATCH` | `/api/v1/prompts/{prompt_ref}` | Update Prompt |

| `DELETE` | `/api/v1/prompts/{prompt_ref}` | Delete Prompt |

| `GET` | `/api/v1/prompts/{prompt_ref}/versions` | List Versions |

| `POST` | `/api/v1/prompts/{prompt_ref}/versions` | Create Version |

| `GET` | `/api/v1/prompts/{prompt_ref}/versions/{number}` | Get Version |

| `POST` | `/api/v1/prompts/{prompt_ref}/activate` | Activate Version — Rollback / promote: point the active label at any existing version. History is never deleted. |

| `GET` | `/api/v1/prompts/{prompt_ref}/diff` | Diff |

| `POST` | `/api/v1/prompts/{prompt_ref}/execute` | Execute |

| `POST` | `/api/v1/prompts/{prompt_ref}/execute/stream` | Execute Stream — Server-sent events for a single target: `delta` events, then a final `done` event with usage/latency. |



### Datasets



| Method | Path | Operation |

|---|---|---|

| `GET` | `/api/v1/datasets` | List Datasets |

| `POST` | `/api/v1/datasets` | Create Dataset |

| `POST` | `/api/v1/datasets/import` | Import Dataset |

| `GET` | `/api/v1/datasets/{dataset_id}` | Get Dataset |

| `PATCH` | `/api/v1/datasets/{dataset_id}` | Update Dataset |

| `DELETE` | `/api/v1/datasets/{dataset_id}` | Delete Dataset |

| `GET` | `/api/v1/datasets/{dataset_id}/versions` | List Versions |

| `POST` | `/api/v1/datasets/{dataset_id}/versions` | Create Version |

| `GET` | `/api/v1/datasets/{dataset_id}/records` | List Records |

| `GET` | `/api/v1/datasets/{dataset_id}/export` | Export Dataset |



### Evaluations



| Method | Path | Operation |

|---|---|---|

| `GET` | `/api/v1/metrics` | Metric Catalog — Available evaluators with family, version, inputs, defaults. All scores are normalized to 0–1. |

| `POST` | `/api/v1/evaluations` | Create Evaluation |

| `GET` | `/api/v1/evaluations` | List Evaluations |

| `GET` | `/api/v1/evaluations/{run_id}` | Get Evaluation |

| `DELETE` | `/api/v1/evaluations/{run_id}` | Delete Run |

| `GET` | `/api/v1/evaluations/{run_id}/progress` | Progress |

| `GET` | `/api/v1/evaluations/{run_id}/results` | Results |

| `POST` | `/api/v1/evaluations/{run_id}/cancel` | Cancel |

| `POST` | `/api/v1/evaluations/{run_id}/retry-failed` | Retry Failed |

| `GET` | `/api/v1/evaluations/{run_id}/export` | Export Results |



### Experiments



| Method | Path | Operation |

|---|---|---|

| `GET` | `/api/v1/experiments` | List Experiments |

| `POST` | `/api/v1/experiments` | Create Experiment |

| `GET` | `/api/v1/experiments/{exp_id}` | Get Experiment |

| `PATCH` | `/api/v1/experiments/{exp_id}` | Update Experiment |

| `DELETE` | `/api/v1/experiments/{exp_id}` | Delete Experiment |

| `POST` | `/api/v1/experiments/{exp_id}/runs` | Rerun |

| `GET` | `/api/v1/experiments/{exp_id}/compare` | Compare — Comparative table (run × variant) and historical metric series across the experiment's runs. |

| `GET` | `/api/v1/evaluations/{run_id}/record-comparison` | Record Comparison — Side-by-side outputs of every variant for each record (model / prompt comparison). |



### Analytics



| Method | Path | Operation |

|---|---|---|

| `GET` | `/api/v1/analytics/overview` | Overview |

| `GET` | `/api/v1/analytics/requests` | Requests |

| `GET` | `/api/v1/analytics/latency` | Latency |

| `GET` | `/api/v1/analytics/tokens` | Tokens |

| `GET` | `/api/v1/analytics/cost` | Cost |

| `GET` | `/api/v1/analytics/quality` | Quality |

| `GET` | `/api/v1/analytics/errors` | Errors |

| `GET` | `/api/v1/analytics/models` | Models |

| `GET` | `/api/v1/analytics/report` | Report — Downloadable activity + evaluation report for the selected window. |



### Alerts



| Method | Path | Operation |

|---|---|---|

| `GET` | `/api/v1/alerts` | List Events |

| `POST` | `/api/v1/alerts` | Create Rule |

| `GET` | `/api/v1/alerts/summary` | Summary |

| `GET` | `/api/v1/alerts/rules` | List Rules |

| `PATCH` | `/api/v1/alerts/rules/{rule_id}` | Update Rule |

| `DELETE` | `/api/v1/alerts/rules/{rule_id}` | Delete Rule |

| `POST` | `/api/v1/alerts/rules/{rule_id}/test` | Test Rule |

| `POST` | `/api/v1/alerts/rules/{rule_id}/evaluate` | Evaluate Now |

| `PATCH` | `/api/v1/alerts/{event_id}` | Patch Event |

| `POST` | `/api/v1/alerts/{event_id}/acknowledge` | Acknowledge |

| `POST` | `/api/v1/alerts/{event_id}/resolve` | Resolve |



### Notifications



| Method | Path | Operation |

|---|---|---|

| `GET` | `/api/v1/notifications` | List Notifications |

| `POST` | `/api/v1/notifications/{notification_id}/read` | Mark Read |

| `POST` | `/api/v1/notifications/read-all` | Mark All Read |



### Search



| Method | Path | Operation |

|---|---|---|

| `GET` | `/api/v1/search` | Search |



### Background jobs



| Method | Path | Operation |

|---|---|---|

| `GET` | `/api/v1/jobs` | List Jobs |

| `GET` | `/api/v1/jobs/{job_id}` | Get Job |



### Health



| Method | Path | Operation |

|---|---|---|

| `GET` | `/health` | Health |

| `GET` | `/health/ready` | Ready |



