from __future__ import annotations

import json
import threading
import time

import httpx

import llminsight
from llminsight.transport import HttpTransport


def _payload(i: int) -> dict:
    return {"trace_id": f"t{i}", "name": "x", "environment": "test", "tags": [], "metadata": {}, "spans": []}


class Recorder:
    def __init__(self, responses: list[int] | None = None, delay: float = 0.0) -> None:
        self.responses = list(responses or [])
        self.batches: list[list[dict]] = []
        self.headers: list[httpx.Headers] = []
        self.delay = delay
        self.lock = threading.Lock()

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if self.delay:
            time.sleep(self.delay)
        with self.lock:
            status = self.responses.pop(0) if self.responses else 202
            body = json.loads(request.content)
            if status < 300:
                self.batches.append(body["traces"])
            self.headers.append(request.headers)
        if status == 429:
            return httpx.Response(429, headers={"Retry-After": "0"}, json={"error": {"message": "slow down"}})
        return httpx.Response(status, json={"error": {"message": "nope"}} if status >= 400 else {"accepted_traces": 1})


def _transport(rec: Recorder, **kw) -> HttpTransport:
    kw.setdefault("flush_interval", 0.05)
    return HttpTransport("http://ingest.test/", "lli_secret", http_client=httpx.Client(transport=httpx.MockTransport(rec)), **kw)


def test_batches_and_auth_header():
    rec = Recorder()
    t = _transport(rec, flush_at=10)
    for i in range(25):
        t.enqueue(_payload(i))
    assert t.flush(5)
    sent = [p["trace_id"] for b in rec.batches for p in b]
    assert sent == [f"t{i}" for i in range(25)]
    assert max(len(b) for b in rec.batches) <= 10
    assert rec.headers[0]["authorization"] == "Bearer lli_secret"
    assert rec.headers[0]["user-agent"].startswith("llminsight-sdk-python/")
    assert t.stats.sent_traces == 25
    t.shutdown(1)


def test_retries_transient_failures():
    rec = Recorder([503, 429, 202])
    t = _transport(rec, max_retries=3, max_backoff=0.01)
    t.enqueue(_payload(1))
    assert t.flush(5)
    assert t.stats.retries == 2 and t.stats.sent_traces == 1
    t.shutdown(1)


def test_permanent_rejection_is_dropped_not_retried():
    rec = Recorder([401])
    t = _transport(rec, max_retries=5)
    t.enqueue(_payload(1))
    assert t.flush(5)
    assert t.stats.retries == 0 and t.stats.dropped_rejected == 1 and rec.batches == []
    t.shutdown(1)


def test_413_splits_batch():
    rec = Recorder([413])
    t = _transport(rec, flush_at=4)
    for i in range(4):
        t.enqueue(_payload(i))
    assert t.flush(5)
    assert sorted(len(b) for b in rec.batches) == [2, 2]
    t.shutdown(1)


def test_server_down_never_raises_and_drops_after_retries():
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    t = HttpTransport("http://down.test", "k", http_client=httpx.Client(transport=httpx.MockTransport(down)), flush_interval=0.05, max_retries=2, max_backoff=0.01)
    t.enqueue(_payload(1))
    assert t.flush(5)
    assert t.stats.dropped_failed == 1 and t.stats.retries == 2
    t.shutdown(1)


def test_bounded_queue_drops_oldest():
    rec = Recorder(delay=0.2)
    t = _transport(rec, flush_at=1, max_queue_size=5, flush_interval=10)
    for i in range(50):
        t.enqueue(_payload(i))
    assert t.flush(10)
    assert t.stats.dropped_overflow >= 40
    sent = [p["trace_id"] for b in rec.batches for p in b]
    assert "t49" in sent  # newest data survives
    t.shutdown(1)


def test_enqueue_does_not_block_on_slow_server():
    rec = Recorder(delay=0.5)
    t = _transport(rec, flush_at=1)
    start = time.perf_counter()
    for i in range(1000):
        t.enqueue(_payload(i))
    elapsed = time.perf_counter() - start
    assert elapsed < 0.25, f"enqueue blocked for {elapsed:.3f}s"
    t.shutdown(0.1)


def test_spool_persists_and_resends(tmp_path):
    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    t1 = HttpTransport("http://x", "k", http_client=httpx.Client(transport=httpx.MockTransport(down)), flush_interval=0.05, max_retries=0, spool_dir=tmp_path)
    t1.enqueue(_payload(7))
    t1.flush(5)
    t1.shutdown(1)
    assert t1.stats.spooled == 1

    rec = Recorder()
    t2 = _transport(rec, spool_dir=tmp_path)
    assert t2.flush(5)
    assert [p["trace_id"] for b in rec.batches for p in b] == ["t7"]
    assert not (tmp_path / "llminsight-spool.jsonl").exists()
    t2.shutdown(1)


def test_shutdown_respects_deadline_when_server_hangs():
    rec = Recorder([503] * 100)
    t = _transport(rec, max_retries=100, max_backoff=5)
    t.enqueue(_payload(1))
    start = time.perf_counter()
    t.shutdown(timeout=1.0)
    assert time.perf_counter() - start < 3.0


def test_client_end_to_end_over_http_transport():
    rec = Recorder()
    c = llminsight.LLMInsight(api_key="lli_x", host="http://ingest.test", http_client=httpx.Client(transport=httpx.MockTransport(rec)), flush_interval=0.05)
    with c.trace("hello", user_id="u"):
        with c.span("child", type="tool"):
            pass
    assert c.flush(5)
    (trace,) = rec.batches[0]
    assert trace["name"] == "hello" and len(trace["spans"]) == 2
    assert c.stats()["sent_traces"] == 1
    c.shutdown(1)
