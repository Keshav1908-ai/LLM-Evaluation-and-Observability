from __future__ import annotations

from datetime import UTC, datetime, timedelta

from tests.conftest import ApiClient

T0 = datetime(2026, 6, 1, 12, 0, tzinfo=UTC)


def ts(ms: int) -> str:
    return (T0 + timedelta(milliseconds=ms)).isoformat()


def rag_trace(tid: str = "rag-1", error: bool = False, model: str = "gpt-4o") -> dict:
    return {
        "trace_id": tid,
        "name": "customer-support",
        "session_id": "sess-42",
        "environment": "production",
        "tags": ["support", "rag"],
        "input": {"question": "How do I reset my password? email me at jane@corp.com"},
        "spans": [
            {"span_id": "root", "name": "agent", "type": "agent", "start_time": ts(0), "end_time": ts(1500)},
            {"span_id": "ret", "parent_span_id": "root", "name": "retrieve-docs", "type": "retrieval", "start_time": ts(10), "end_time": ts(310), "output": {"documents": 3}},
            {
                "span_id": "gen", "parent_span_id": "root", "name": "llm-generation", "type": "llm", "provider": "openai", "model": model,
                "start_time": ts(320), "end_time": ts(1480), "input_tokens": 1000, "output_tokens": 500, "time_to_first_token_ms": 210,
                "input": {"messages": [{"role": "user", "content": "key sk-abcdefghijklmnop1234"}]},
                "status": "error" if error else "ok",
                **({"error": {"type": "RateLimitError", "message": "429 from provider", "category": "rate_limit"}} if error else {}),
            },
            {"span_id": "tool", "parent_span_id": "gen", "name": "lookup-user", "type": "tool", "start_time": ts(400), "end_time": ts(600)},
        ],
    }


async def test_ingest_builds_hierarchy_rollups_and_cost(api: ApiClient) -> None:
    r = await api.post("/api/v1/traces", json=rag_trace())
    assert r.status_code == 202 and r.json()["accepted_spans"] == 4
    t = (await api.get("/api/v1/traces/rag-1")).json()
    assert t["duration_ms"] == 1500
    assert t["span_count"] == 4 and t["error_count"] == 0 and t["status"] == "ok"
    assert t["input_tokens"] == 1000 and t["output_tokens"] == 500
    assert t["primary_model"] == "gpt-4o"
    # gpt-4o sample price: $2.50 in / $10.00 out per 1M tokens
    assert abs(t["estimated_cost"] - (1000 * 2.5 + 500 * 10) / 1e6) < 1e-9
    by_id = {s["span_identifier"]: s for s in t["spans"]}
    assert by_id["root"]["level"] == 0 and by_id["gen"]["level"] == 1 and by_id["tool"]["level"] == 2
    assert by_id["tool"]["parent_span_id"] == by_id["gen"]["id"]
    # self time: gen 1160ms minus tool 200ms
    assert by_id["gen"]["self_time_ms"] == 960
    # Listing never includes payloads
    listing = (await api.get("/api/v1/traces")).json()
    assert "input" not in listing["items"][0]


async def test_span_detail_includes_payload_pricing_and_redaction(api: ApiClient) -> None:
    await api.post("/api/v1/traces", json=rag_trace())
    t = (await api.get("/api/v1/traces/rag-1")).json()
    gen = next(s for s in t["spans"] if s["span_identifier"] == "gen")
    detail = (await api.get(f"/api/v1/spans/{gen['id']}")).json()
    assert "[REDACTED:api_key]" in str(detail["input"])
    assert "sk-abcdefghijklmnop1234" not in str(detail)
    assert detail["pricing"]["version"] == 1 and detail["pricing"]["is_estimate"] is True
    assert detail["time_to_first_token_ms"] == 210


async def test_email_redaction_when_enabled(api: ApiClient) -> None:
    settings = (await api.get(f"/api/v1/projects/{api.project_id}/settings")).json()
    settings["redaction"]["rules"] = ["email", "api_key"]
    assert (await api.put(f"/api/v1/projects/{api.project_id}/settings", json=settings)).status_code == 200
    await api.post("/api/v1/traces", json=rag_trace("red-1"))
    t = (await api.get("/api/v1/traces/red-1")).json()
    assert "jane@corp.com" not in str(t["input"]) and "[REDACTED:email]" in str(t["input"])


async def test_ingestion_is_idempotent_and_merges(api: ApiClient) -> None:
    trace = rag_trace("idem-1")
    first, second = trace["spans"][:2], trace["spans"][2:]
    await api.post("/api/v1/traces", json={**trace, "spans": first})
    await api.post("/api/v1/traces", json={**trace, "spans": second})
    await api.post("/api/v1/traces", json=trace)  # full retry
    t = (await api.get("/api/v1/traces/idem-1")).json()
    assert t["span_count"] == 4
    assert t["input_tokens"] == 1000


async def test_error_propagates_and_filters(api: ApiClient) -> None:
    await api.post("/api/v1/traces/batch", json={"traces": [rag_trace("ok-1"), rag_trace("err-1", error=True, model="claude-haiku-4-5")]})
    errs = (await api.get("/api/v1/traces", params={"status": "error"})).json()
    assert [i["trace_identifier"] for i in errs["items"]] == ["err-1"]
    by_model = (await api.get("/api/v1/traces", params={"model": "claude-haiku-4-5"})).json()
    assert by_model["total"] == 1
    assert (await api.get("/api/v1/traces", params={"q": "sess-42"})).json()["total"] == 2
    assert (await api.get("/api/v1/traces", params={"q": "lookup-user"})).json()["total"] == 2  # span name search
    assert (await api.get("/api/v1/traces", params={"tag": "rag"})).json()["total"] == 2
    assert (await api.get("/api/v1/traces", params={"min_latency_ms": 2000})).json()["total"] == 0
    facets = (await api.get("/api/v1/traces/facets")).json()
    assert {"gpt-4o", "claude-haiku-4-5"} <= set(facets["models"])


async def test_cursor_pagination_is_stable(api: ApiClient) -> None:
    traces = []
    for i in range(7):
        t = rag_trace(f"p-{i}")
        for s in t["spans"]:
            s["start_time"] = (datetime.fromisoformat(s["start_time"]) + timedelta(minutes=i)).isoformat()
            s["end_time"] = (datetime.fromisoformat(s["end_time"]) + timedelta(minutes=i)).isoformat()
        traces.append(t)
    await api.post("/api/v1/traces/batch", json={"traces": traces})
    seen: list[str] = []
    cursor = None
    while True:
        params = {"limit": 3, **({"cursor": cursor} if cursor else {})}
        page = (await api.get("/api/v1/traces", params=params)).json()
        seen += [i["trace_identifier"] for i in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break
    assert seen == [f"p-{i}" for i in reversed(range(7))]


async def test_validation_errors(api: ApiClient) -> None:
    bad = rag_trace("bad")
    bad["spans"][1]["end_time"] = ts(-100)  # ends before it starts
    r = await api.post("/api/v1/traces", json=bad)
    assert r.status_code == 422
    dup = rag_trace("dup")
    dup["spans"].append(dup["spans"][0])
    assert (await api.post("/api/v1/traces", json=dup)).status_code == 422
    assert (await api.post("/api/v1/traces", json={"trace_id": "x y!"})).status_code == 422


async def test_otlp_json_ingestion(api: ApiClient) -> None:
    start = int(T0.timestamp() * 1e9)
    payload = {
        "resourceSpans": [{
            "resource": {"attributes": [{"key": "service.name", "value": {"stringValue": "rag-api"}},
                                        {"key": "deployment.environment", "value": {"stringValue": "staging"}}]},
            "scopeSpans": [{"spans": [
                {"traceId": "5b8efff798038103d269b633813fc60c", "spanId": "eee19b7ec3c1b174", "name": "chat gpt-4o",
                 "startTimeUnixNano": str(start), "endTimeUnixNano": str(start + 800_000_000),
                 "attributes": [
                     {"key": "gen_ai.operation.name", "value": {"stringValue": "chat"}},
                     {"key": "gen_ai.system", "value": {"stringValue": "openai"}},
                     {"key": "gen_ai.request.model", "value": {"stringValue": "gpt-4o"}},
                     {"key": "gen_ai.usage.input_tokens", "value": {"intValue": "120"}},
                     {"key": "gen_ai.usage.output_tokens", "value": {"intValue": "40"}},
                     {"key": "custom.attr", "value": {"stringValue": "kept"}},
                 ]},
                {"traceId": "5b8efff798038103d269b633813fc60c", "spanId": "aaa19b7ec3c1b174", "parentSpanId": "eee19b7ec3c1b174",
                 "name": "vector-search", "startTimeUnixNano": str(start + 10_000_000), "endTimeUnixNano": str(start + 90_000_000),
                 "status": {"code": 2, "message": "timeout"},
                 "attributes": [{"key": "llminsight.span.type", "value": {"stringValue": "retrieval"}}]},
            ]}],
        }]
    }
    r = await api.post("/api/v1/otel/v1/traces", json=payload)
    assert r.status_code == 202, r.text
    t = (await api.get("/api/v1/traces/5b8efff798038103d269b633813fc60c")).json()
    assert t["environment"] == "staging" and t["status"] == "error" and t["input_tokens"] == 120
    llm = next(s for s in t["spans"] if s["type"] == "llm")
    detail = (await api.get(f"/api/v1/spans/{llm['id']}")).json()
    assert detail["metadata"]["otel_attributes"]["custom.attr"] == "kept"
    assert next(s for s in t["spans"] if s["type"] == "retrieval")["has_error"]


async def test_export_and_delete(api: ApiClient) -> None:
    await api.post("/api/v1/traces", json=rag_trace("exp-1"))
    csv_body = (await api.get("/api/v1/traces/export", params={"format": "csv"})).text
    assert "exp-1" in csv_body.splitlines()[1]
    assert (await api.delete("/api/v1/traces/exp-1")).status_code == 204
    assert (await api.get("/api/v1/traces/exp-1")).status_code == 404


async def test_versioned_pricing_applies_by_effective_date(api: ApiClient) -> None:
    # New project-scoped price effective after T0 must not affect a span that started before it.
    r = await api.post("/api/v1/models/pricing", json={"provider": "openai", "model_identifier": "gpt-4o", "input_price_per_million": 100,
                                                       "output_price_per_million": 100, "effective_at": (T0 + timedelta(days=1)).isoformat()})
    assert r.status_code == 201
    await api.post("/api/v1/traces", json=rag_trace("price-old"))
    late = rag_trace("price-new")
    for s in late["spans"]:
        s["start_time"] = (datetime.fromisoformat(s["start_time"]) + timedelta(days=2)).isoformat()
        s["end_time"] = (datetime.fromisoformat(s["end_time"]) + timedelta(days=2)).isoformat()
    await api.post("/api/v1/traces", json=late)
    old = (await api.get("/api/v1/traces/price-old")).json()["estimated_cost"]
    new = (await api.get("/api/v1/traces/price-new")).json()["estimated_cost"]
    assert abs(old - 0.0075) < 1e-9
    assert abs(new - 1500 * 100 / 1e6) < 1e-9


async def test_retention_sweep_deletes_only_expired_traces(api: ApiClient) -> None:
    from app.jobs.tasks import sweep_retention

    now = datetime.now(UTC)
    for tid, age_days in (("old-1", 45), ("new-1", 1)):
        start = now - timedelta(days=age_days)
        trace = {"trace_id": tid, "name": "t", "spans": [{"span_id": "s", "name": "s", "type": "custom",
                 "start_time": start.isoformat(), "end_time": (start + timedelta(seconds=1)).isoformat()}]}
        assert (await api.post("/api/v1/traces", json=trace)).status_code in (200, 202)
    settings = (await api.get(f"/api/v1/projects/{api.project_id}/settings")).json()
    settings["retention_days"] = 30
    assert (await api.put(f"/api/v1/projects/{api.project_id}/settings", json=settings)).status_code == 200

    assert await sweep_retention() == 1
    assert (await api.get("/api/v1/traces/old-1")).status_code == 404
    assert (await api.get("/api/v1/traces/new-1")).status_code == 200
    logs = (await api.get(f"/api/v1/organizations/{api.org_id}/audit-logs", params={"action": "project.retention_run"})).json()
    assert logs["total"] == 1 and logs["items"][0]["actor_type"] == "system"


async def test_batch_size_and_body_size_are_bounded(api: ApiClient) -> None:
    traces = [{"trace_id": f"b-{i}", "name": "t", "spans": []} for i in range(501)]
    r = await api.post("/api/v1/traces/batch", json={"traces": traces})
    assert r.status_code == 422

    from app.core.config import get_settings

    limit = get_settings().max_request_body_bytes
    r = await api.post("/api/v1/traces", content=b"{" + b" " * (limit + 1) + b"}", headers={"Content-Type": "application/json"})
    assert r.status_code == 413 and r.json()["error"]["code"] == "payload_too_large"
