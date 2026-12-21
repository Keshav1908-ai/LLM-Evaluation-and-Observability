"""SDK → real LLMInsight backend. Run with a server up:

    LLMINSIGHT_HOST=http://127.0.0.1:8000 LLMINSIGHT_API_KEY=lli_... pytest -m live

The key needs the ``ingest`` and ``read`` scopes (the demo seed key has both).
"""

from __future__ import annotations

import os
import time
import uuid

import httpx
import pytest

import llminsight

pytestmark = pytest.mark.live

HOST = os.environ.get("LLMINSIGHT_HOST")
KEY = os.environ.get("LLMINSIGHT_API_KEY")


@pytest.fixture
def live():
    if not HOST or not KEY:
        pytest.skip("LLMINSIGHT_HOST / LLMINSIGHT_API_KEY not set")
    c = llminsight.LLMInsight(api_key=KEY, host=HOST, environment="sdk-test", flush_interval=0.1)
    yield c
    c.shutdown(5)


def _get_trace(trace_identifier: str) -> dict:
    headers = {"Authorization": f"Bearer {KEY}"}
    for _ in range(50):
        r = httpx.get(f"{HOST}/api/v1/traces", params={"q": trace_identifier, "limit": 5}, headers=headers, timeout=10)
        r.raise_for_status()
        items = [t for t in r.json()["items"] if t["trace_identifier"] == trace_identifier]
        if items:
            detail = httpx.get(f"{HOST}/api/v1/traces/{items[0]['id']}", headers=headers, timeout=10)
            detail.raise_for_status()
            return detail.json()
        time.sleep(0.1)
    raise AssertionError(f"trace {trace_identifier} never appeared")


def test_sdk_trace_is_ingested_priced_and_nested(live):
    marker = uuid.uuid4().hex[:8]

    @llminsight.observe(type="retrieval", client=live)
    def retrieve(q: str) -> list[str]:
        return ["Refunds take 14 days."]

    with live.trace(f"sdk-live-{marker}", user_id="sdk-user", tags=["sdk-test"]) as root:
        retrieve("refunds?")
        with live.span("generate", type="llm", model="gpt-4o-mini", provider="openai") as gen:
            gen.set_usage(1000, 200).set_output("14 days")
        with pytest.raises(ZeroDivisionError):
            with live.span("faulty-tool", type="tool"):
                1 / 0  # noqa: B018
    assert live.flush(10)
    assert live.stats()["sent_traces"] == 1

    trace = _get_trace(root.trace_id)
    assert trace["name"] == f"sdk-live-{marker}"
    assert trace["environment"] == "sdk-test" and trace["user_identifier"] == "sdk-user"
    assert trace["span_count"] == 4 and trace["error_count"] == 1 and trace["status"] == "error"
    assert trace["input_tokens"] == 1000 and trace["output_tokens"] == 200
    spans = {s["name"]: s for s in trace["spans"]}
    assert spans["generate"]["level"] == 1 and spans["generate"]["estimated_cost"] is not None
    assert spans["faulty-tool"]["has_error"]
