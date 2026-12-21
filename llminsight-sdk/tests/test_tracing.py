from __future__ import annotations

import asyncio
import threading

import pytest
from conftest import by_name

import llminsight
from llminsight import observe


def test_nested_decorators_build_one_trace(client, mem):
    @observe(type="retrieval")
    def retrieve(query: str) -> list[str]:
        return ["doc-a", "doc-b"]

    @observe(type="llm")
    def generate(question: str, docs: list[str]) -> str:
        llminsight.current_span().set_model("gpt-4o-mini", "openai").set_usage(120, 30)
        return "answer"

    @observe(type="agent", name="pipeline")
    def pipeline(question: str) -> str:
        llminsight.update_current_trace(user_id="u-1", session_id="s-1", tags=["rag"])
        return generate(question, retrieve(question))

    assert pipeline("what is the refund policy?") == "answer"

    assert len(mem.payloads) == 1  # sent once, when the root span ended
    payload = mem.payloads[0]
    spans = by_name(mem)
    root = spans["pipeline"]
    assert payload["name"] == "pipeline"
    assert payload["user_id"] == "u-1" and payload["session_id"] == "s-1" and payload["tags"] == ["rag"]
    assert payload["environment"] == "test"
    assert root["parent_span_id"] is None
    assert spans["test_nested_decorators_build_one_trace.<locals>.retrieve"]["parent_span_id"] == root["span_id"]
    gen = spans["test_nested_decorators_build_one_trace.<locals>.generate"]
    assert gen["parent_span_id"] == root["span_id"]
    assert gen["type"] == "llm" and gen["model"] == "gpt-4o-mini" and gen["provider"] == "openai"
    assert gen["input_tokens"] == 120 and gen["output_tokens"] == 30
    assert gen["input"] == {"question": "what is the refund policy?", "docs": ["doc-a", "doc-b"]}
    assert payload["input"] == {"question": "what is the refund policy?"}  # trace I/O defaults to the root's
    assert payload["output"] == "answer"
    assert len(payload["trace_id"]) == 32


def test_exceptions_are_recorded_and_reraised(client, mem):
    @observe
    def boom() -> None:
        raise ValueError("bad input")

    with pytest.raises(ValueError, match="bad input"):
        boom()
    span = mem.spans[0]
    assert span["status"] == "error"
    assert span["error"]["type"] == "ValueError" and span["error"]["message"] == "bad input"
    assert span["error"]["category"] == "validation"
    assert "Traceback" in span["error"]["stack"]


async def test_async_context_isolation(client, mem):
    """Concurrent tasks must not leak spans into each other's traces."""

    @observe
    async def leaf(i: int) -> int:
        await asyncio.sleep(0.01 * (3 - i))
        return i

    async def run(i: int) -> None:
        async with llminsight.trace(f"request-{i}"):
            await leaf(i)

    await asyncio.gather(*(run(i) for i in range(3)))
    assert len(mem.payloads) == 3
    for p in mem.payloads:
        root = next(s for s in p["spans"] if s["parent_span_id"] is None)
        child = next(s for s in p["spans"] if s["parent_span_id"] is not None)
        assert child["parent_span_id"] == root["span_id"]
        assert p["name"] == root["name"]


def test_thread_isolation(client, mem):
    def worker(i: int) -> None:
        with llminsight.trace(f"job-{i}"):
            with llminsight.span("step"):
                pass

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(mem.payloads) == 8
    assert all(len(p["spans"]) == 2 for p in mem.payloads)


def test_generators_keep_span_open_until_exhausted(client, mem):
    @observe(type="llm")
    def stream():
        yield "Hel"
        yield "lo"

    with llminsight.trace("chat"):
        assert "".join(stream()) == "Hello"
    s = by_name(mem)["test_generators_keep_span_open_until_exhausted.<locals>.stream"]
    assert s["output"] == "Hello" and s["end_time"] >= s["start_time"]


async def test_async_generator(client, mem):
    @observe(name="astream")
    async def astream():
        for t in ("a", "b", "c"):
            yield t

    out = [t async for t in astream()]
    assert out == ["a", "b", "c"]
    assert by_name(mem)["astream"]["output"] == "abc"


def test_abandoned_generator_still_ends_span(client, mem):
    @observe(name="gen")
    def gen():
        yield 1
        yield 2

    g = gen()
    next(g)
    g.close()
    assert by_name(mem)["gen"]["output"] == [1]


def test_trace_waits_for_open_children(client, mem):
    with llminsight.trace("request") as root:
        background = root.span("background-job", type="tool")
    assert mem.payloads == []  # root ended but a child is still running
    background.end(output="done")
    assert len(mem.payloads) == 1 and len(mem.payloads[0]["spans"]) == 2


def test_span_started_after_flush_is_sent_in_follow_up_payload(client, mem):
    with llminsight.trace("request") as root:
        pass
    with root.span("late-callback", type="tool"):
        pass
    assert len(mem.payloads) == 2
    assert mem.payloads[0]["trace_id"] == mem.payloads[1]["trace_id"]
    assert mem.payloads[1]["name"] == "request"  # name stays the root's, so the server merge keeps it
    assert [s["name"] for s in mem.payloads[1]["spans"]] == ["late-callback"]


def test_remote_parent_continues_trace(client, mem):
    parsed = llminsight.parse_traceparent("00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01")
    assert parsed == ("4bf92f3577b34da6a3ce929d0e0e4736", "00f067aa0ba902b7")
    with client.start_span("handler", parent=None, trace_id=parsed[0], parent_span_id=parsed[1]) as span:
        assert llminsight.get_traceparent() == f"00-{parsed[0]}-{span.span_id}-01"
    assert mem.payloads[0]["trace_id"] == parsed[0]
    assert mem.spans[0]["parent_span_id"] == parsed[1]
    assert llminsight.parse_traceparent("garbage") is None
    assert llminsight.parse_traceparent("00-" + "0" * 32 + "-00f067aa0ba902b7-01") is None


def test_sampling_is_deterministic_and_children_follow_root(mem):
    c = llminsight.LLMInsight(transport=mem, sample_rate=0.5)
    for _ in range(400):
        with c.trace("t"):
            with c.span("child"):
                pass
    kept = len(mem.payloads)
    assert 140 < kept < 260  # ~50 %
    assert all(len(p["spans"]) == 2 for p in mem.payloads)  # never a partial trace
    assert c._sampled("abc") == c._sampled("abc")
    off = llminsight.LLMInsight(transport=mem, sample_rate=0.0)
    with off.trace("t") as t:
        assert not t.is_recording
    assert len(mem.payloads) == kept


def test_disabled_client_is_a_noop(monkeypatch, mem):
    monkeypatch.delenv("LLMINSIGHT_API_KEY", raising=False)
    c = llminsight.LLMInsight()
    assert not c.enabled
    with c.trace("t") as t:
        t.set_usage(1, 2).set_output("x")
        assert not t.is_recording
    assert c.flush() is True
    explicit_off = llminsight.LLMInsight(transport=mem, enabled=False)
    with explicit_off.trace("t"):
        pass
    assert mem.payloads == []


def test_capture_content_false_and_redaction(mem):
    c = llminsight.LLMInsight(transport=mem, capture_content=False)
    with c.trace("t", input="secret prompt") as t:
        t.set_output("secret answer").set_metadata(team="a")
    p = mem.payloads[-1]
    assert "input" not in p and "output" not in p
    assert "input" not in p["spans"][0] and "output" not in p["spans"][0]
    assert p["spans"][0]["metadata"] == {"team": "a"}

    def redact(v):
        return v.replace("alice@example.com", "[email]") if isinstance(v, str) else v

    c2 = llminsight.LLMInsight(transport=mem, redact=redact)
    with c2.trace("t", input="mail alice@example.com"):
        pass
    assert mem.payloads[-1]["input"] == "mail [email]"

    def broken(v):
        raise RuntimeError("nope")

    c3 = llminsight.LLMInsight(transport=mem, redact=broken)
    with c3.trace("t", input="pii"):
        pass
    assert mem.payloads[-1]["input"] == "[redaction failed]"  # fail closed, never send unredacted


def test_unserializable_and_huge_values_are_bounded(client, mem):
    class Weird:
        def __repr__(self) -> str:
            raise RuntimeError("no repr")

    with llminsight.trace("t", input={"obj": Weird(), "big": "x" * 100_000, "items": list(range(10_000))}):
        pass
    data = mem.payloads[0]["input"]
    assert data["obj"].startswith("<unserializable")
    assert len(data["big"]) < 33_000 and "truncated" in data["big"]
    assert len(data["items"]) == 500


def test_update_trace_name_and_prompt_version(client, mem):
    with llminsight.trace("auto-name") as t:
        t.update_trace(name="explicit", prompt_version_id="2b1b5a9e-8f0e-4a51-9a0b-6a4f8a1b2c3d", metadata={"k": 1})
        t.set_name("renamed-span")
    p = mem.payloads[0]
    assert p["name"] == "explicit" and p["metadata"] == {"k": 1}
    assert p["prompt_version_id"] == "2b1b5a9e-8f0e-4a51-9a0b-6a4f8a1b2c3d"
    assert p["spans"][0]["name"] == "renamed-span"


def test_first_token_time(client, mem):
    with llminsight.trace("t") as t:
        t.record_first_token()
        t.record_first_token()  # only the first counts
    assert mem.spans[0]["time_to_first_token_ms"] >= 0


def test_trace_status_follows_root_span(client, mem):
    with llminsight.trace("recovered") as root:
        try:
            with root.span("attempt-1", type="tool"):
                raise TimeoutError("slow")
        except TimeoutError:
            pass
        with root.span("attempt-2", type="tool"):
            pass
    assert mem.payloads[-1]["status"] == "ok"
    assert by_name(mem)["attempt-1"]["status"] == "error"

    with pytest.raises(RuntimeError):
        with llminsight.trace("failed"):
            raise RuntimeError("unhandled")
    assert mem.payloads[-1]["status"] == "error"
