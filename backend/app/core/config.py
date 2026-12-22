"""Application settings loaded from environment variables / .env."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

DEV_SECRET = "dev-insecure-secret-change-me"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "LLMInsight"
    app_version: str = "1.0.0"
    environment: Literal["development", "test", "production"] = "development"
    debug: bool = False

    # Database: postgresql+asyncpg://... in production; sqlite+aiosqlite for zero-infra dev/tests.
    database_url: str = "sqlite+aiosqlite:///./llminsight.db"
    database_echo: bool = False

    # Redis is optional. When unset or unreachable, the in-process queue and in-memory rate limiter are used.
    redis_url: str | None = None
    job_backend: Literal["inline", "arq"] = "inline"

    # Secrets. ENCRYPTION_KEY must be a urlsafe base64 32-byte Fernet key in production.
    secret_key: str = Field(default=DEV_SECRET, min_length=16)
    encryption_key: str | None = None

    # Sessions
    session_cookie_name: str = "llminsight_session"
    csrf_cookie_name: str = "llminsight_csrf"
    session_ttl_hours: int = 24 * 7
    cookie_secure: bool = False
    password_reset_ttl_minutes: int = 30

    # CORS (only needed when the frontend is not proxied through Next.js rewrites)
    cors_origins: list[str] = ["http://localhost:3000"]

    # Rate limits (requests per window)
    rate_limit_enabled: bool = True
    # Largest accepted request body (bytes). Dataset uploads and trace batches must fit; 0 disables the check.
    max_request_body_bytes: int = 25 * 1024 * 1024
    rate_limit_auth_per_minute: int = 20
    rate_limit_default_per_minute: int = 600
    rate_limit_ingest_per_minute: int = 3000

    # Uploads
    max_upload_bytes: int = 10 * 1024 * 1024
    max_ingest_batch: int = 500

    # Alerting
    alert_sweep_interval_seconds: int = 60
    # How often trace retention (per-project retention_days) is enforced.
    retention_sweep_interval_seconds: int = 3600
    # Alert webhooks are posted by the server, so private/loopback/link-local destinations are refused
    # (SSRF guard). Enable only for local development against a webhook receiver on your own machine.
    webhook_allow_private_networks: bool = False

    # Observability of the platform itself
    otel_exporter_otlp_endpoint: str | None = None
    log_level: str = "INFO"
    log_json: bool = True

    # Comma-separated importable modules registering @custom_evaluator functions.
    evaluator_plugins: str | None = None

    # Expose password-reset tokens in API responses (development only, so the flow works without a mailer).
    expose_reset_tokens: bool = True

    # Outbound email (invitations, password reset, email alerts). See app/core/mailer.py.
    mail_backend: Literal["disabled", "console", "smtp", "memory"] = "console"
    mail_from: str = "LLMInsight <no-reply@localhost>"
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: str | None = None
    smtp_starttls: bool = True
    smtp_ssl: bool = False
    smtp_timeout_seconds: float = 10
    # Base URL of the web app, used to build links in emails.
    public_app_url: str = "http://localhost:3000"

    # Retention for records outside the per-project trace window (0 keeps them forever).
    notification_retention_days: int = Field(default=90, ge=0)
    audit_log_retention_days: int = Field(default=365, ge=0)

    # Custom redaction patterns run with a per-string time budget so a pathological regex cannot stall ingestion.
    redaction_regex_timeout_ms: int = Field(default=50, ge=1)

    # Overlap window when an API key is rotated: the old key keeps working this long (hours).
    api_key_rotation_grace_hours_default: int = Field(default=24, ge=0, le=24 * 30)

    @field_validator("cors_origins", mode="before")
    @classmethod
    def _split_origins(cls, v: object) -> object:
        if isinstance(v, str) and not v.startswith("["):
            return [o.strip() for o in v.split(",") if o.strip()]
        return v

    @model_validator(mode="after")
    def _production_guard(self) -> Settings:
        """Refuse to boot a production deployment with development secrets or insecure cookies."""
        if self.environment == "production":
            problems = []
            if self.secret_key == DEV_SECRET or len(self.secret_key) < 32:
                problems.append("SECRET_KEY must be a random value of at least 32 characters")
            if not self.encryption_key:
                problems.append("ENCRYPTION_KEY must be set (Fernet key)")
            if not self.cookie_secure:
                problems.append("COOKIE_SECURE must be true")
            if self.expose_reset_tokens:
                problems.append("EXPOSE_RESET_TOKENS must be false")
            if self.mail_backend in ("console", "memory"):
                problems.append("MAIL_BACKEND must be smtp or disabled (console would log reset links)")
            if self.mail_backend == "smtp" and not self.smtp_host:
                problems.append("SMTP_HOST must be set when MAIL_BACKEND=smtp")
            if problems:
                raise ValueError("Unsafe production configuration: " + "; ".join(problems))
        return self

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @property
    def is_production(self) -> bool:
        return self.environment == "production"


@lru_cache
def get_settings() -> Settings:
    return Settings()
