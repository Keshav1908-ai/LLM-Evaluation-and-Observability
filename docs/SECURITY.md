# Security

This document describes how LLMInsight protects accounts, tenant data and secrets, what is tested, and the known limitations. Every control listed here is implemented in this repository. Where a control is only partial, it is listed under [Known limitations](#known-limitations).

## Threat model in one paragraph

LLMInsight stores prompts, model outputs and provider credentials for several organizations in one deployment. The main risks:

- One tenant reading or changing another tenant's data.
- Theft of provider API keys or LLMInsight ingest keys.
- Sensitive user data (PII, secrets pasted into prompts) persisting in traces.
- Session attacks against the web app (CSRF, session theft).
- The server being used to reach internal networks (SSRF).
- Resource exhaustion through oversized payloads.

## Authentication

| Control | Implementation |
|---|---|
| Password hashing | Argon2id via `argon2-cffi` (t=3, m=64 MiB, p=4); hashes are re-computed on login when parameters change (`app/core/security.py`). |
| Password policy | 10–200 characters, at least three of lowercase / uppercase / digits / symbols. Enforced on the server; the web app mirrors it for instant feedback. |
| Login enumeration | Unknown emails run a dummy Argon2 verification, so response time doesn't reveal whether an account exists. The error message is the same in both cases. |
| Sessions | Opaque random token (`secrets.token_urlsafe(32)`) in an `HttpOnly`, `SameSite=Lax` cookie (`Secure` when `COOKIE_SECURE=true`). Only the SHA-256 of the token is stored. Sessions expire (`SESSION_TTL_HOURS`) and are revoked on logout, on password change (other sessions) and on password reset (all sessions). |
| CSRF | Double-submit token: a second, readable cookie whose value must be echoed in `X-CSRF-Token` on every state-changing request made with a session. It is compared in constant time against the value bound to the session. API-key requests are not cookie-based and don't need it. |
| Password reset | Single-use tokens, stored hashed, expire after `PASSWORD_RESET_TTL_MINUTES`. The reset link is emailed through the configured mailer (`MAIL_BACKEND`). The email is sent in the background, so response time doesn't reveal whether the account exists. In development the token is also returned by the API (`EXPOSE_RESET_TOKENS=true`); production refuses to start with that enabled. |
| Machine credentials | Project API keys `lli_<43 random chars>`. They are scoped (`ingest`, `read`, `prompts`), optionally expiring, and revocable. Only a SHA-256 hash and a 12-character display prefix are stored; the full key is shown once at creation. `last_used_at` is updated at most once a minute. |
| Key rotation | `POST /projects/{id}/api-keys/{key_id}/rotate` issues a replacement with the same name, scopes and lifetime. The old key keeps working for a grace period (`grace_hours`, default `API_KEY_ROTATION_GRACE_HOURS_DEFAULT`); `0` revokes it at once. The grace never extends the old key past its own expiry. Each rotation is audit-logged with both prefixes. |

## Authorization and tenant isolation

- **Roles.**
  - Organization roles: `owner`, `admin` and `member`. Owners and admins act as project owners on every project in their organization.
  - Project roles: `owner`, `developer` and `viewer`.
  - Each role maps to explicit permissions in `app/core/permissions.py`, such as `traces:delete`, `providers:manage` and `api_keys:manage`.
- **Every project-scoped request** resolves the project from the `X-Project-ID` header (or the API key's own project). It then loads the caller's effective role and requires a named permission. Queries always filter by that `project_id`.
- **IDs from other tenants return 404, not 403**, so callers cannot probe which resources exist.
- **The web app hides actions the user can't take.** This is a usability feature only; the API enforces every check.
- **Tests.** `tests/test_authorization.py` covers cross-tenant access to projects, traces and spans, API keys being bound to their own project, revoked and invalid keys, viewer (read-only) and developer limits, protection of the last owner, invitations and audit logging. Every other module reuses the same project-context dependency, so the same check guards it.

## Secrets

- **Provider credentials** (OpenAI, Anthropic, Gemini and others):
  - Encrypted at rest with Fernet (AES-128-CBC + HMAC-SHA256) using `ENCRYPTION_KEY`.
  - The API never returns them; responses carry a masked hint such as `sk-…a1b2`.
  - To rotate a key, send a new one; omitting the field keeps the stored key.
- **Logs.** Structured logs never include request bodies, prompts, completions, credentials or tokens. Webhook failures log only the exception class.
- **Audit logs.** They record who did what (for example `provider.update` with `rotated_key: true`), never the values involved.
- **Production guard.** With `ENVIRONMENT=production` the server refuses to start unless all of these hold:
  - `SECRET_KEY` is random and at least 32 characters.
  - `ENCRYPTION_KEY` is set.
  - `COOKIE_SECURE=true`.
  - `EXPOSE_RESET_TOKENS=false`.
  - `MAIL_BACKEND` is `smtp` (with `SMTP_HOST`) or `disabled`. `console` would write reset links into log storage.
- **Repository hygiene.** `.env` files are git-ignored; only `.env.example` files with development placeholders are committed. CI uses throwaway values.

## Data protection

- **Redaction at ingest.** Configurable per project (Settings → Data & privacy). It runs before anything is written to the database:
  - Built-in detectors: API keys and tokens, credit-card-like numbers, email addresses, phone numbers and IPv4 addresses.
  - Custom regular expressions. They run on the `regex` engine with a per-string time budget (`REDACTION_REGEX_TIMEOUT_MS`, default 50 ms). If a pattern runs out of time on a value, the whole value is replaced with `[REDACTED:timeout]`: it fails closed and is never stored unredacted. When the policy is saved, patterns are probed with adversarial inputs, and ones that backtrack catastrophically, or that match the empty string, are rejected.
  - Key-based redaction for JSON fields such as `password`, `authorization` and `api_key`, at any depth.
  - Matches become `[REDACTED:<rule>]`.
- **Payload storage switch.** `store_payloads=false` keeps timing, tokens, cost and status but drops inputs and outputs at ingest.
- **SDK-side controls.** `capture_content=False` sends no inputs or outputs at all, and a `redact=` hook runs in your process before data leaves it.
- **Retention.** A scheduled sweep (hourly by default; `RETENTION_SWEEP_INTERVAL_SECONDS`), also runnable on demand, deletes:
  - traces older than the project's `retention_days`;
  - finished evaluation runs (with their results) older than the project's `evaluation_retention_days`, when set. Runs still used as a baseline are kept;
  - notifications older than `NOTIFICATION_RETENTION_DAYS` (90) and audit log entries older than `AUDIT_LOG_RETENTION_DAYS` (365). Either can be set to 0 to keep forever.

  Each scheduled project deletion is audit-logged as a system action.
- **Deletion.** Projects, traces, datasets, prompts and evaluation runs can be deleted by users with the matching permission. Deletes cascade at the database level.

## Abuse and resource limits

| Limit | Default | Where |
|---|---|---|
| Rate limit, auth endpoints | 20 / min / IP | `RATE_LIMIT_AUTH_PER_MINUTE` (in-memory, or Redis when `REDIS_URL` is set) |
| Rate limit, ingestion | 3000 / min / key | `RATE_LIMIT_INGEST_PER_MINUTE` |
| Rate limit, everything else | 600 / min / principal | `RATE_LIMIT_DEFAULT_PER_MINUTE` |
| Request body | 25 MiB, rejected with 413 before parsing | `MAX_REQUEST_BODY_BYTES` (ASGI middleware) |
| Trace batch | 500 traces | `MAX_INGEST_BATCH` |
| Spans per trace | 2000 | schema |
| Dataset upload | 10 MiB; `.jsonl`, `.json` and `.csv` only, content-checked | `MAX_UPLOAD_BYTES` |
| Evaluation concurrency | 1–16 per run | schema |

## Outbound requests (SSRF)

- **Alert webhooks** are posted by the server. URLs must be `http(s)`. Before each delivery the host is resolved, and private, loopback, link-local, reserved, multicast and unspecified addresses are refused. Redirects are not followed. `WEBHOOK_ALLOW_PRIVATE_NETWORKS=true` lifts the address check for local development only.
- **Provider base URLs** intentionally allow private addresses, because local model servers (Ollama, vLLM, LM Studio) are a primary use case. Only project owners (`providers:manage`) can set them. Treat that permission as trusted.

## Web application

- The browser talks only to the Next.js origin. `/api/*` is proxied to FastAPI, so cookies stay first-party and no CORS opening is needed.
- Security headers on every page: `X-Content-Type-Options: nosniff`, `X-Frame-Options: DENY`, `Referrer-Policy: strict-origin-when-cross-origin`, and a restrictive `Permissions-Policy`. The `X-Powered-By` header is disabled.
- Trace payloads, model outputs and dataset records are rendered as text through React, never as HTML. There is no `dangerouslySetInnerHTML` on user data.
- Monaco is served from the app's own origin (`public/monaco`), not from a CDN.

## Verification

- **Backend tests (run on both SQLite and PostgreSQL in CI)** cover:
  - authentication flows, CSRF and session revocation
  - RBAC, tenant isolation, API-key scopes and API-key rotation
  - redaction, including regex time limits
  - the webhook SSRF guard
  - body and batch limits, and bounded gzip decompression on the OTLP endpoint
  - mail delivery: reset links, invitations and email alerts
  - every retention policy
- **Playwright** checks:
  - Unauthenticated redirects.
  - Wrong-password handling.
  - That an invalid API key gets 401.
  - That credit-card numbers sent through ingestion are stored redacted.

## Known limitations

- **No MFA, SSO or SCIM.** Accounts are email and password only.
- **SMTP only.** Mail goes through stdlib `smtplib` (STARTTLS or implicit TLS). There is no provider API integration, no bounce handling and no retry queue: a failed send is logged and dropped.
- **The in-memory rate limiter is per process.** Use Redis (`REDIS_URL`) when running several API workers.
- **Encryption key rotation is not automated.** Changing `ENCRYPTION_KEY` makes stored provider keys unreadable until they are re-entered.
- **Datasets and prompts are not subject to retention.** They are kept until deleted.

## Reporting a vulnerability

Please don't open a public issue. Email the maintainer listed on the repository profile with steps to reproduce. You'll get an acknowledgement within a few days.
