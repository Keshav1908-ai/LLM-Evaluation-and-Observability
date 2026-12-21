from __future__ import annotations

from datetime import UTC, datetime, timedelta

from app.core.config import get_settings
from app.core.rate_limit import InMemoryLimiter, set_limiter
from tests.conftest import ApiClient, make_http


def _trace(i: int, duration_ms: int, status: str = "ok", model: str = "gpt-4o-mini", env: str = "production") -> dict:
    start = datetime.now(UTC) - timedelta(minutes=30) + timedelta(seconds=i)
    end = start + timedelta(milliseconds=duration_ms)
    return {
        "trace_id": f"a-{i}", "name": "chat", "environment": env, "tags": ["t1"] if i % 2 else ["t2"],
        "spans": [{"span_id": "s", "name": "llm", "type": "llm", "provider": "openai", "model": model, "start_time": start.isoformat(),
                   "end_time": end.isoformat(), "input_tokens": 100, "output_tokens": 50, "status": status,
                   **({"error": {"message": "boom", "category": "timeout"}} if status == "error" else {})}],
    }


async def _seed(api: ApiClient) -> None:
    traces = [_trace(i, (i + 1) * 100, "error" if i % 5 == 0 else "ok", "gpt-4o-mini" if i < 6 else "claude-haiku-4-5", "production" if i < 8 else "staging")
              for i in range(10)]
    assert (await api.post("/api/v1/traces/batch", json={"traces": traces})).status_code == 202


async def test_overview_aggregates_match_inputs(api: ApiClient) -> None:
    await _seed(api)
    o = (await api.get("/api/v1/analytics/overview", params={"range": "24h"})).json()
    t = o["totals"]
    assert t["requests"] == 10 and t["failed"] == 2 and t["error_rate"] == 0.2
    assert t["avg_latency_ms"] == 550.0
    # durations 100..1000: p50 = 550, p95 = 955 (linear interpolation)
    assert t["latency_p50_ms"] == 550.0 and t["latency_p95_ms"] == 955.0
    assert t["input_tokens"] == 1000 and t["output_tokens"] == 500
    assert t["cost_is_estimate"] is True and t["estimated_cost"] > 0
    assert sum(b["requests"] for b in o["series"]) == 10
    assert {m["key"] for m in o["models"]} == {"gpt-4o-mini", "claude-haiku-4-5"}


async def test_filters_and_breakdowns(api: ApiClient) -> None:
    await _seed(api)
    staging = (await api.get("/api/v1/analytics/overview", params={"environment": "staging"})).json()["totals"]
    assert staging["requests"] == 2
    cost = (await api.get("/api/v1/analytics/cost", params={"range": "7d", "period": "day"})).json()
    assert cost["is_estimate"] and {r["key"] for r in cost["by_environment"]} == {"production", "staging"}
    assert {r["key"] for r in cost["by_tag"]} == {"t1", "t2"}
    assert abs(sum(r["cost"] for r in cost["series"]) - cost["total"]) < 1e-9
    models = (await api.get("/api/v1/analytics/models")).json()["models"]
    mini = next(m for m in models if m["model"] == "gpt-4o-mini")
    assert mini["requests"] == 6 and mini["error_rate"] == round(2 / 6, 4)
    lat = (await api.get("/api/v1/analytics/latency")).json()
    assert sum(h["count"] for h in lat["histogram"]) == 10 and lat["slow_spans"][0]["name"] == "llm"
    errs = (await api.get("/api/v1/analytics/errors")).json()
    assert errs["by_category"][0] == {"category": "timeout", "count": 2}
    report = (await api.get("/api/v1/analytics/report", params={"format": "md"})).text
    assert "# LLMInsight report" in report and "Estimated cost" in report


async def test_latency_alert_fires_once_and_respects_cooldown(api: ApiClient) -> None:
    await _seed(api)
    rule = (await api.post("/api/v1/alerts", json={"name": "p95 too slow", "metric": "latency_p95", "operator": "gt", "threshold": 500,
                                                  "window_minutes": 120, "severity": "warning"})).json()
    test = (await api.post(f"/api/v1/alerts/rules/{rule['id']}/test")).json()
    assert test["breached"] and test["observed_value"] == 955.0
    first = (await api.post(f"/api/v1/alerts/rules/{rule['id']}/evaluate")).json()
    assert first["status"] == "open" and "latency_p95" in first["message"]
    second = (await api.post(f"/api/v1/alerts/rules/{rule['id']}/evaluate")).json()
    assert second is None  # cooldown: no duplicate
    summary = (await api.get("/api/v1/alerts/summary")).json()
    assert summary["open"] == 1 and summary["by_severity"]["warning"] == 1
    notif = (await api.get("/api/v1/notifications")).json()
    assert notif["unread"] >= 1 and notif["items"][0]["kind"] == "alert"


async def test_budget_alert_and_no_fire_when_ok(api: ApiClient) -> None:
    await _seed(api)
    ok = (await api.post("/api/v1/alerts", json={"name": "budget", "metric": "cost", "operator": "gt", "threshold": 1000, "window_minutes": 1440})).json()
    assert (await api.post(f"/api/v1/alerts/rules/{ok['id']}/evaluate")).json() is None
    low = (await api.post("/api/v1/alerts", json={"name": "tiny budget", "metric": "cost", "operator": "gt", "threshold": 0.00001, "window_minutes": 1440,
                                                 "severity": "critical"})).json()
    assert (await api.post(f"/api/v1/alerts/rules/{low['id']}/evaluate")).json()["severity"] == "critical"


async def test_rule_validation(api: ApiClient) -> None:
    r = await api.post("/api/v1/alerts", json={"name": "x", "metric": "error_rate", "operator": "gt", "threshold": 5})
    assert r.status_code == 422
    r = await api.post("/api/v1/alerts", json={"name": "x", "metric": "provider_availability", "operator": "lt", "threshold": 1})
    assert r.status_code == 422


async def test_sdk_style_ingestion_with_api_key(api: ApiClient) -> None:
    key = (await api.post(f"/api/v1/projects/{api.project_id}/api-keys", json={"name": "sdk", "scopes": ["ingest"]})).json()["key"]
    c = make_http()
    r = await c.post("/api/v1/traces/batch", json={"traces": [_trace(1, 200)]}, headers={"Authorization": f"Bearer {key}"})
    assert r.status_code == 202
    t = (await api.get("/api/v1/traces/a-1")).json()
    assert t["source"] == "sdk"
    # ingest-only key cannot read
    assert (await c.get("/api/v1/traces", headers={"Authorization": f"Bearer {key}"})).status_code == 403


async def test_rate_limiting_on_auth_endpoints() -> None:
    settings = get_settings()
    settings.rate_limit_enabled = True
    set_limiter(InMemoryLimiter())
    try:
        c = make_http()
        codes = [(await c.post("/api/v1/auth/login", json={"email": "x@example.com", "password": "Whatever-123"})).status_code
                 for _ in range(settings.rate_limit_auth_per_minute + 3)]
        assert codes[0] == 401 and codes[-1] == 429
        r = await c.post("/api/v1/auth/login", json={"email": "x@example.com", "password": "Whatever-123"})
        assert r.headers["Retry-After"] and r.json()["error"]["code"] == "rate_limited"
    finally:
        settings.rate_limit_enabled = False
        set_limiter(InMemoryLimiter())


async def test_health_and_metrics_endpoints() -> None:
    c = make_http()
    assert (await c.get("/health")).json()["status"] == "ok"
    ready = (await c.get("/health/ready")).json()
    assert ready["checks"]["database"] == "ok"
    metrics = (await c.get("/metrics")).text
    assert "llminsight_http_request_duration_seconds" in metrics
    openapi = (await c.get("/openapi.json")).json()
    assert "/api/v1/traces" in openapi["paths"]


async def test_provider_secrets_never_returned(api: ApiClient) -> None:
    r = await api.post("/api/v1/providers", json={"name": "openai", "provider": "openai", "api_key": "sk-supersecretvalue123456", "default_model": "gpt-4o"})
    assert r.status_code == 201
    body = r.json()
    assert "sk-supersecretvalue123456" not in r.text and body["credential_hint"] == "sk-…3456" and body["has_credentials"]
    listing = await api.get("/api/v1/providers")
    assert "supersecret" not in listing.text
    from sqlalchemy import select

    from app.core.database import get_sessionmaker
    from app.models import ProviderConnection

    async with get_sessionmaker()() as db:
        row = await db.scalar(select(ProviderConnection).where(ProviderConnection.name == "openai"))
    assert row is not None and "supersecret" not in (row.encrypted_credentials or "")
    # missing key for a provider that requires one
    r = await api.post("/api/v1/providers", json={"name": "anth", "provider": "anthropic"})
    assert r.status_code == 422


async def test_webhook_url_must_be_http(api: ApiClient) -> None:
    url = f"/api/v1/projects/{api.project_id}/settings"
    settings = (await api.get(url)).json()
    settings["notifications"]["webhook_url"] = "javascript:alert(1)"
    assert (await api.put(url, json=settings)).status_code == 422
    settings["notifications"]["webhook_url"] = "https://hooks.example.com/x"
    assert (await api.put(url, json=settings)).json()["notifications"]["webhook_url"] == "https://hooks.example.com/x"


async def test_webhook_ssrf_guard_blocks_private_destinations() -> None:
    import pytest

    from app.modules.alerts.channels import UnsafeDestinationError, check_webhook_destination

    for bad in ("http://127.0.0.1:8000/hook", "http://169.254.169.254/latest/meta-data", "http://10.0.0.5/x", "http://[::1]/x", "ftp://example.com/x"):
        with pytest.raises(UnsafeDestinationError):
            await check_webhook_destination(bad)
    s = get_settings()
    s.webhook_allow_private_networks = True
    try:
        await check_webhook_destination("http://127.0.0.1:8000/hook")  # allowed when explicitly opted in
    finally:
        s.webhook_allow_private_networks = False
