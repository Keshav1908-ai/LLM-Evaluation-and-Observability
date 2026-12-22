"""FastAPI application factory."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from sqlalchemy import text

from app.core.body_limit import BodySizeLimitMiddleware
from app.core.config import get_settings
from app.core.database import create_all, dispose_engine, get_engine, get_sessionmaker, init_engine
from app.core.errors import register_error_handlers
from app.core.logging import configure_logging
from app.core.rate_limit import RateLimitMiddleware
from app.core.telemetry import RequestContextMiddleware, metrics_endpoint, setup_opentelemetry
from app.evaluation.registry import load_plugins

logger = logging.getLogger("llminsight")

API_PREFIX = "/api/v1"


def _api_router() -> APIRouter:
    from app.modules.alerts.router import router as alerts
    from app.modules.analytics.router import router as analytics
    from app.modules.auth.router import router as auth
    from app.modules.datasets.router import router as datasets
    from app.modules.evaluations.router import router as evaluations
    from app.modules.experiments.router import router as experiments
    from app.modules.jobs.router import router as jobs
    from app.modules.notifications.router import router as notifications
    from app.modules.organizations.router import router as organizations
    from app.modules.projects.router import router as projects
    from app.modules.prompts.router import router as prompts
    from app.modules.providers.router import router as providers
    from app.modules.search.router import router as search
    from app.modules.tracing.otel import router as otel
    from app.modules.tracing.router import router as traces

    api = APIRouter(prefix=API_PREFIX)
    for r in (auth, organizations, projects, providers, traces, otel, prompts, datasets, evaluations, experiments,
              analytics, alerts, notifications, search, jobs):
        api.include_router(r)
    return api


async def _startup() -> None:
    from app.jobs.queue import init_queue
    from app.modules.providers.service import ensure_global_catalog

    settings = get_settings()
    init_engine()
    if settings.is_sqlite:
        # SQLite (zero-infra mode) creates the schema directly; PostgreSQL is managed by Alembic.
        await create_all()
    async with get_sessionmaker()() as db:
        await ensure_global_catalog(db)
    load_plugins()
    await init_queue()


async def _shutdown() -> None:
    from app.core.mailer import drain_mail
    from app.jobs.queue import shutdown_queue

    await drain_mail()
    await shutdown_queue()
    await dispose_engine()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    await _startup()
    logger.info("LLMInsight API started", extra={"environment": get_settings().environment})
    yield
    await _shutdown()


def create_app() -> FastAPI:
    settings = get_settings()
    configure_logging(settings.log_level, settings.log_json)
    app = FastAPI(
        title="LLMInsight API",
        version=settings.app_version,
        description=(
            "LLM evaluation and observability platform. Authenticate with a session cookie (browser) "
            "or `Authorization: Bearer lli_…` project API key (SDK). Project-scoped endpoints read the "
            "`X-Project-ID` header (API keys are bound to their project)."
        ),
        lifespan=lifespan,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )
    register_error_handlers(app)
    app.add_middleware(RateLimitMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=["X-Request-ID"],
    )
    app.add_middleware(BodySizeLimitMiddleware, max_bytes=settings.max_request_body_bytes)
    app.add_middleware(RequestContextMiddleware)
    app.include_router(_api_router())
    app.add_route("/metrics", metrics_endpoint, include_in_schema=False)

    @app.get("/health", tags=["health"])
    async def health() -> dict[str, str]:
        return {"status": "ok", "version": settings.app_version}

    @app.get("/health/ready", tags=["health"])
    async def ready() -> dict[str, object]:
        from app.jobs.queue import queue_status

        checks: dict[str, object] = {}
        try:
            async with get_engine().connect() as conn:
                await conn.execute(text("SELECT 1"))
            checks["database"] = "ok"
        except Exception as exc:  # noqa: BLE001
            checks["database"] = f"error: {exc.__class__.__name__}"
        checks["queue"] = await queue_status()
        ok = checks["database"] == "ok"
        return {"status": "ready" if ok else "degraded", "checks": checks}

    setup_opentelemetry(app)
    return app


app = create_app()
