"""Mail transport, API key rotation, extended retention, redaction time limits and OTLP protobuf/gzip ingestion."""

from __future__ import annotations

import gzip
import uuid
from datetime import UTC, datetime, timedelta

import pytest_asyncio

from app.core.mailer import MemoryMailer, drain_mail, set_mailer
from tests.conftest import STRONG_PASSWORD, ApiClient, drain, make_http, mock_provider_id, signup


@pytest_asyncio.fixture(loop_scope="session")
async def outbox():  # type: ignore[no-untyped-def]
    mailer = MemoryMailer()
    set_mailer(mailer)
    yield mailer.outbox
    set_mailer(None)


# ---------------------------------------------------------------- mail


async def test_password_reset_sends_email_with_working_link(outbox) -> None:  # type: ignore[no-untyped-def]
    email = f"reset-{uuid.uuid4().hex[:6]}@example.com"
    client = await signup(email=email)
    r = await client.post("/api/v1/auth/forgot-password", json={"email": email})
    assert r.status_code == 200
    await drain_mail()
    assert len(outbox) == 1 and outbox[0].to == [email]
    link = next(line for line in outbox[0].text.splitlines() if "/reset-password?token=" in line)
    token = link.split("token=", 1)[1]
    assert token == r.json()["dev_reset_token"]
    assert outbox[0].html and "Reset password" in outbox[0].html
    assert (await client.post("/api/v1/auth/reset-password", json={"token": token, "password": STRONG_PASSWORD + "x"})).status_code == 204

    # Unknown accounts get the same response and no email.
    r = await client.post("/api/v1/auth/forgot-password", json={"email": "nobody@example.com"})
    await drain_mail()
    assert r.status_code == 200 and len(outbox) == 1


async def test_invitation_email_for_new_and_existing_users(api: ApiClient, outbox) -> None:  # type: ignore[no-untyped-def]
    r = await api.post(f"/api/v1/organizations/{api.org_id}/members", json={"email": "New.Person@Example.com", "role": "member"})
    assert r.status_code == 201 and r.json()["status"] == "invited"
    existing = await signup(email="existing-user@example.com", org="Elsewhere")
    r = await api.post(f"/api/v1/organizations/{api.org_id}/members", json={"email": "existing-user@example.com", "role": "admin"})
    assert r.json()["status"] == "added"
    await drain_mail()
    by_to = {m.to[0]: m for m in outbox}
    assert "/register?email=new.person%40example.com" in by_to["new.person@example.com"].text
    assert "Acme" in by_to["new.person@example.com"].subject
    assert "/login" in by_to["existing-user@example.com"].text and "added you" in by_to["existing-user@example.com"].text
    await existing.c.aclose()


async def test_email_alert_channel_sends(api: ApiClient, outbox) -> None:  # type: ignore[no-untyped-def]
    from app.jobs.tasks import sweep_all_alerts

    settings = (await api.get(f"/api/v1/projects/{api.project_id}/settings")).json()
    settings["notifications"]["email_recipients"] = ["oncall@example.com"]
    assert (await api.put(f"/api/v1/projects/{api.project_id}/settings", json=settings)).status_code == 200
    now = datetime.now(UTC)
    for i in range(3):
        start = now - timedelta(minutes=2, seconds=i)
        await api.post("/api/v1/traces", json={"trace_id": f"slow-{i}", "name": "t", "spans": [
            {"span_id": "s", "name": "s", "type": "llm", "start_time": start.isoformat(), "end_time": (start + timedelta(seconds=9)).isoformat()}]})
    rule = await api.post("/api/v1/alerts", json={"name": "Slow", "metric": "latency_p95", "operator": "gt", "threshold": 1000,
                                                  "window_minutes": 15, "severity": "warning", "configuration": {"channels": ["in_app", "email"], "min_requests": 1}})
    assert rule.status_code == 201, rule.text
    assert await sweep_all_alerts(api.project_id) == 1
    assert len(outbox) == 1 and outbox[0].to == ["oncall@example.com"] and "[WARNING] Slow" in outbox[0].subject
    events = (await api.get("/api/v1/alerts")).json()["items"]
    deliveries = events[0]["context"]["deliveries"]
    email = next(d for d in deliveries if d["channel"] == "email")
    assert email["sent"] == 1 and email["backend"] == "memory"


def test_production_refuses_console_mailer() -> None:
    import pytest

    from app.core.config import Settings

    base = {"environment": "production", "secret_key": "x" * 40, "encryption_key": "k", "cookie_secure": True, "expose_reset_tokens": False}
    with pytest.raises(ValueError, match="MAIL_BACKEND"):
        Settings(**base, mail_backend="console")
    with pytest.raises(ValueError, match="SMTP_HOST"):
        Settings(**base, mail_backend="smtp")
    assert Settings(**base, mail_backend="smtp", smtp_host="smtp.example.com").smtp_port == 587


# ---------------------------------------------------------------- api key rotation


async def test_api_key_rotation_keeps_old_key_during_grace(api: ApiClient) -> None:
    created = (await api.post(f"/api/v1/projects/{api.project_id}/api-keys",
                              json={"name": "sdk", "scopes": ["ingest"], "expires_in_days": 90})).json()
    r = await api.post(f"/api/v1/projects/{api.project_id}/api-keys/{created['id']}/rotate", json={"grace_hours": 2})
    assert r.status_code == 201, r.text
    rotated = r.json()
    assert rotated["key"] != created["key"] and rotated["name"] == "sdk" and rotated["scopes"] == ["ingest"]
    assert rotated["replaced"]["id"] == created["id"] and rotated["replaced"]["revoked_at"] is None
    old_until = datetime.fromisoformat(rotated["replaced"]["expires_at"])
    assert timedelta(hours=1.9) < old_until - datetime.now(UTC) <= timedelta(hours=2)
    # New key inherits the original 90-day lifetime.
    assert datetime.fromisoformat(rotated["expires_at"]) - datetime.now(UTC) > timedelta(days=89)

    c = make_http()
    now = datetime.now(UTC).isoformat()
    trace = {"trace_id": "rot-1", "name": "t", "spans": [{"span_id": "s", "name": "s", "type": "custom", "start_time": now, "end_time": now}]}
    for key in (created["key"], rotated["key"]):
        assert (await c.post("/api/v1/traces", json=trace, headers={"Authorization": f"Bearer {key}"})).status_code in (200, 202)

    # Rotating again with grace 0 revokes immediately.
    r2 = (await api.post(f"/api/v1/projects/{api.project_id}/api-keys/{rotated['id']}/rotate", json={"grace_hours": 0})).json()
    assert r2["replaced"]["revoked_at"] is not None
    assert (await c.post("/api/v1/traces", json=trace, headers={"Authorization": f"Bearer {rotated['key']}"})).status_code == 401
    # Revoked keys cannot be rotated.
    again = await api.post(f"/api/v1/projects/{api.project_id}/api-keys/{rotated['id']}/rotate", json={})
    assert again.status_code == 409 and again.json()["error"]["code"] == "api_key_inactive"
    logs = (await api.get(f"/api/v1/organizations/{api.org_id}/audit-logs", params={"action": "api_key.rotate"})).json()
    assert logs["total"] == 2
    await c.aclose()


async def test_api_key_rotation_is_tenant_scoped(api: ApiClient, other_api: ApiClient) -> None:
    created = (await api.post(f"/api/v1/projects/{api.project_id}/api-keys", json={"name": "k"})).json()
    r = await other_api.post(f"/api/v1/projects/{other_api.project_id}/api-keys/{created['id']}/rotate", json={})
    assert r.status_code == 404


# ---------------------------------------------------------------- retention


async def test_evaluation_notification_and_audit_retention(api: ApiClient) -> None:
    import io
    import json

    from sqlalchemy import select, update

    from app.core.database import get_sessionmaker
    from app.jobs.tasks import sweep_retention_all
    from app.models import AuditLog, EvaluationResult, EvaluationRun, Notification

    provider = await mock_provider_id(api)
    rows = "\n".join(json.dumps({"input": {"q": f"q{i}"}, "expected_output": f"a{i}"}) for i in range(2))
    ds = (await api.post("/api/v1/datasets/import", files={"file": ("d.jsonl", io.BytesIO(rows.encode()), "application/x-ndjson")},
                         data={"name": "ret"})).json()["dataset_id"]
    run_ids = []
    for name in ("old-baseline", "old-plain", "fresh"):
        body = {"name": name, "dataset_id": ds, "targets": [{"provider_connection_id": provider, "model": "mock-small"}],
                "metrics": [{"name": "exact_match"}]}
        if name == "fresh":
            body["baseline_run_id"] = run_ids[0]
        r = await api.post("/api/v1/evaluations", json=body)
        assert r.status_code == 202, r.text
        run_ids.append(r.json()["id"])
    await drain()

    old = datetime.now(UTC) - timedelta(days=400)
    async with get_sessionmaker()() as db:
        await db.execute(update(EvaluationRun).where(EvaluationRun.id.in_([uuid.UUID(run_ids[0]), uuid.UUID(run_ids[1])])).values(created_at=old))
        user_id = (await db.scalar(select(AuditLog.actor_id).where(AuditLog.actor_id.is_not(None))))
        db.add(Notification(user_id=user_id, kind="system", title="old", created_at=old))
        db.add(Notification(user_id=user_id, kind="system", title="new"))
        db.add(AuditLog(action="old.thing", resource_type="x", created_at=old))
        await db.commit()

    # Evaluation retention is off by default; the platform-wide notification/audit windows (90/365 days) always apply.
    totals = await sweep_retention_all()
    assert totals["deleted_evaluation_runs"] == 0
    assert totals["deleted_notifications"] == 1 and totals["deleted_audit_logs"] == 1

    settings = (await api.get(f"/api/v1/projects/{api.project_id}/settings")).json()
    settings["evaluation_retention_days"] = 30
    assert (await api.put(f"/api/v1/projects/{api.project_id}/settings", json=settings)).status_code == 200
    totals = await sweep_retention_all()
    assert totals["deleted_evaluation_runs"] == 1  # the old baseline is still referenced, so it stays
    assert (await api.get(f"/api/v1/evaluations/{run_ids[1]}")).status_code == 404
    assert (await api.get(f"/api/v1/evaluations/{run_ids[0]}")).status_code == 200
    async with get_sessionmaker()() as db:
        left = (await db.scalars(select(EvaluationResult.evaluation_run_id).distinct())).all()
        assert uuid.UUID(run_ids[1]) not in left
        titles = {n.title for n in (await db.scalars(select(Notification).where(Notification.kind == "system"))).all()}
        assert titles == {"new"}

    manual = (await api.post(f"/api/v1/projects/{api.project_id}/retention/run")).json()
    assert manual["details"]["deleted_evaluation_runs"] == 0


# ---------------------------------------------------------------- redaction


def test_custom_pattern_timeout_fails_closed() -> None:
    from app.core.redaction import TIMEOUT_PLACEHOLDER, Redactor

    r = Redactor.from_policy({"custom_patterns": [{"name": "evil", "pattern": "(a|aa)+$"}, {"name": "emp", "pattern": r"EMP-\d{6}"}]})
    assert r is not None
    assert r.apply({"x": "id EMP-123456"}) == {"x": "id [REDACTED:emp]"}
    assert r.apply("a" * 60 + "!") == TIMEOUT_PLACEHOLDER and r.timeouts == 1


async def test_slow_or_empty_patterns_rejected_by_settings(api: ApiClient) -> None:
    settings = (await api.get(f"/api/v1/projects/{api.project_id}/settings")).json()
    for pattern, msg in (("(a|aa)+$", "too slow"), ("x*", "empty string"), ("(unclosed", "Invalid pattern")):
        settings["redaction"]["custom_patterns"] = [{"name": "p", "pattern": pattern}]
        r = await api.put(f"/api/v1/projects/{api.project_id}/settings", json=settings)
        assert r.status_code == 422 and msg in json_dumps(r.json()), (pattern, r.text)
    settings["redaction"]["custom_patterns"] = [{"name": "emp", "pattern": r"EMP-\d{6}"}]
    assert (await api.put(f"/api/v1/projects/{api.project_id}/settings", json=settings)).status_code == 200


def json_dumps(v: object) -> str:
    import json

    return json.dumps(v)


# ---------------------------------------------------------------- OTLP protobuf / gzip


def _otlp_proto(trace_id: bytes, start_ns: int) -> bytes:
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest
    from opentelemetry.proto.common.v1.common_pb2 import AnyValue, KeyValue
    from opentelemetry.proto.resource.v1.resource_pb2 import Resource
    from opentelemetry.proto.trace.v1.trace_pb2 import ResourceSpans, ScopeSpans, Span, Status

    def kv(k: str, v: object) -> KeyValue:
        return KeyValue(key=k, value=AnyValue(int_value=v) if isinstance(v, int) else AnyValue(string_value=str(v)))

    root = Span(trace_id=trace_id, span_id=bytes.fromhex("0102030405060708"), name="chat claude",
                start_time_unix_nano=start_ns, end_time_unix_nano=start_ns + 500_000_000, kind=Span.SPAN_KIND_CLIENT,
                attributes=[kv("gen_ai.operation.name", "chat"), kv("gen_ai.provider.name", "anthropic"),
                            kv("gen_ai.request.model", "claude-haiku-4-5"), kv("gen_ai.usage.input_tokens", 70),
                            kv("gen_ai.usage.output_tokens", 30), kv("custom.flag", "yes")])
    child = Span(trace_id=trace_id, span_id=bytes.fromhex("1112131415161718"), parent_span_id=bytes.fromhex("0102030405060708"),
                 name="lookup", start_time_unix_nano=start_ns + 1_000_000, end_time_unix_nano=start_ns + 50_000_000,
                 status=Status(code=Status.STATUS_CODE_ERROR, message="db down"), attributes=[kv("llminsight.span.type", "tool")])
    req = ExportTraceServiceRequest(resource_spans=[ResourceSpans(
        resource=Resource(attributes=[kv("deployment.environment.name", "staging")]),
        scope_spans=[ScopeSpans(spans=[root, child])])])
    return req.SerializeToString()


async def test_otlp_protobuf_and_gzip_ingestion(api: ApiClient) -> None:
    start = int(datetime(2026, 6, 1, tzinfo=UTC).timestamp() * 1e9)
    tid = bytes.fromhex("0af7651916cd43dd8448eb211c80319c")
    body = _otlp_proto(tid, start)
    r = await api.post("/api/v1/otel/v1/traces", content=body, headers={"Content-Type": "application/x-protobuf"})
    assert r.status_code == 202, r.text
    assert r.json()["accepted_spans"] == 2
    t = (await api.get(f"/api/v1/traces/{tid.hex()}")).json()
    assert t["environment"] == "staging" and t["status"] == "error" and t["input_tokens"] == 70
    llm = next(s for s in t["spans"] if s["type"] == "llm")
    tool = next(s for s in t["spans"] if s["type"] == "tool")
    assert llm["model_identifier"] == "claude-haiku-4-5" and tool["has_error"]
    detail = (await api.get(f"/api/v1/spans/{llm['id']}")).json()
    assert detail["metadata"]["otel_attributes"]["custom.flag"] == "yes"
    assert detail["metadata"]["otel_kind"] == "SPAN_KIND_CLIENT"

    # gzip-compressed protobuf, replayed: idempotent upsert, still two spans.
    r = await api.post("/api/v1/otel/v1/traces", content=gzip.compress(body),
                       headers={"Content-Type": "application/x-protobuf", "Content-Encoding": "gzip"})
    assert r.status_code == 202, r.text
    assert len((await api.get(f"/api/v1/traces/{tid.hex()}")).json()["spans"]) == 2


async def test_otlp_rejects_bad_bodies(api: ApiClient) -> None:
    r = await api.post("/api/v1/otel/v1/traces", content=b"\xff\xff\xff", headers={"Content-Type": "application/x-protobuf"})
    assert r.status_code == 422
    r = await api.post("/api/v1/otel/v1/traces", content=b"{}", headers={"Content-Type": "text/plain"})
    assert r.status_code == 422 and r.json()["error"]["code"] == "unsupported_media_type"
    r = await api.post("/api/v1/otel/v1/traces", content=b"{}", headers={"Content-Type": "application/json", "Content-Encoding": "br"})
    assert r.status_code == 422
    r = await api.post("/api/v1/otel/v1/traces", content=b"not gzip", headers={"Content-Type": "application/json", "Content-Encoding": "gzip"})
    assert r.status_code == 422


async def test_otlp_gzip_bomb_is_bounded(api: ApiClient, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from app.core.config import get_settings

    monkeypatch.setattr(get_settings(), "max_request_body_bytes", 10_000)
    bomb = gzip.compress(b'{"resourceSpans": []' + b" " * 200_000 + b"}")
    assert len(bomb) < 10_000
    r = await api.post("/api/v1/otel/v1/traces", content=bomb, headers={"Content-Type": "application/json", "Content-Encoding": "gzip"})
    assert r.status_code == 413
