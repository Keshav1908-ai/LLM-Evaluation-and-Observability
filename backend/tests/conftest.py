from __future__ import annotations

import os
import tempfile
import uuid
from collections.abc import AsyncIterator
from pathlib import Path

_TMP = Path(tempfile.mkdtemp(prefix="llminsight-test-"))
# TEST_DATABASE_URL runs the suite against PostgreSQL (CI does this after `alembic upgrade head`);
# otherwise a throwaway SQLite file is used.
os.environ.update(
    {
        "ENVIRONMENT": "test",
        "DATABASE_URL": os.environ.get("TEST_DATABASE_URL") or f"sqlite+aiosqlite:///{(_TMP / 'test.db').as_posix()}",
        "RATE_LIMIT_ENABLED": "false",
        "LOG_JSON": "false",
        "LOG_LEVEL": "WARNING",
        "SECRET_KEY": "test-secret-key-0123456789",
        "ALERT_SWEEP_INTERVAL_SECONDS": "3600",
        "MAIL_BACKEND": "memory",
    }
)

import httpx  # noqa: E402
import pytest  # noqa: E402
import pytest_asyncio  # noqa: E402

from app.core.config import get_settings  # noqa: E402
from app.core.database import Base, get_engine  # noqa: E402
from app.jobs.queue import InlineQueue, get_queue, set_queue  # noqa: E402
from app.main import _shutdown, _startup, app  # noqa: E402

STRONG_PASSWORD = "Correct-Horse-9-Battery"


@pytest_asyncio.fixture(scope="session", loop_scope="session", autouse=True)
async def _app_lifecycle() -> AsyncIterator[None]:
    set_queue(InlineQueue(run_scheduler=False))
    await _startup()
    yield
    await _shutdown()


@pytest_asyncio.fixture(loop_scope="session", autouse=True)
async def _clean_db() -> AsyncIterator[None]:
    yield
    # Truncate all tables between tests (keeps the schema and the global catalog rows re-created lazily).
    queue = get_queue()
    if isinstance(queue, InlineQueue):
        await queue.drain()
    async with get_engine().begin() as conn:
        for table in reversed(Base.metadata.sorted_tables):
            if table.name in ("models", "model_pricing"):
                await conn.execute(table.delete().where(table.c.project_id.is_not(None)))
            else:
                await conn.execute(table.delete())


class ApiClient:
    """Thin wrapper that tracks the CSRF token and the selected project header."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self.c = client
        self.project_id: str | None = None
        self.org_id: str | None = None

    def _headers(self, extra: dict[str, str] | None = None) -> dict[str, str]:
        h: dict[str, str] = {}
        csrf = self.c.cookies.get(get_settings().csrf_cookie_name)
        if csrf:
            h["X-CSRF-Token"] = csrf
        if self.project_id:
            h["X-Project-ID"] = self.project_id
        h.update(extra or {})
        return h

    async def get(self, url: str, **kw):  # type: ignore[no-untyped-def]
        return await self.c.get(url, headers=self._headers(kw.pop("headers", None)), **kw)

    async def post(self, url: str, **kw):  # type: ignore[no-untyped-def]
        return await self.c.post(url, headers=self._headers(kw.pop("headers", None)), **kw)

    async def patch(self, url: str, **kw):  # type: ignore[no-untyped-def]
        return await self.c.patch(url, headers=self._headers(kw.pop("headers", None)), **kw)

    async def put(self, url: str, **kw):  # type: ignore[no-untyped-def]
        return await self.c.put(url, headers=self._headers(kw.pop("headers", None)), **kw)

    async def delete(self, url: str, **kw):  # type: ignore[no-untyped-def]
        return await self.c.delete(url, headers=self._headers(kw.pop("headers", None)), **kw)


def make_http() -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def signup(email: str | None = None, org: str = "Acme", project: str = "Support Bot") -> ApiClient:
    client = ApiClient(make_http())
    email = email or f"user-{uuid.uuid4().hex[:8]}@example.com"
    r = await client.post("/api/v1/auth/register", json={"email": email, "password": STRONG_PASSWORD, "full_name": "Test User"})
    assert r.status_code == 201, r.text
    r = await client.post("/api/v1/organizations", json={"name": org, "project_name": project})
    assert r.status_code == 201, r.text
    client.org_id = r.json()["id"]
    r = await client.get("/api/v1/projects")
    client.project_id = r.json()[0]["id"]
    return client


@pytest_asyncio.fixture(loop_scope="session")
async def api() -> AsyncIterator[ApiClient]:
    client = await signup()
    yield client
    await client.c.aclose()


@pytest_asyncio.fixture(loop_scope="session")
async def other_api() -> AsyncIterator[ApiClient]:
    client = await signup(org="Globex", project="Other")
    yield client
    await client.c.aclose()


async def mock_provider_id(api: ApiClient) -> str:
    r = await api.get("/api/v1/providers")
    return next(p["id"] for p in r.json() if p["provider"] == "mock")


async def drain() -> None:
    q = get_queue()
    assert isinstance(q, InlineQueue)
    await q.drain()


pytestmark = pytest.mark.asyncio(loop_scope="session")
