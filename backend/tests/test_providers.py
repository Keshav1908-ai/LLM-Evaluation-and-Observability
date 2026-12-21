"""Provider adapter tests against recorded-shape HTTP responses (httpx.MockTransport). No network."""

from __future__ import annotations

import json

import httpx
import pytest

from app.integrations.providers.base import (
    ChatMessage,
    GenerationRequest,
    ProviderAuthError,
    ProviderConfig,
    ProviderRateLimitError,
    ProviderTimeoutError,
    ProviderUnavailableError,
    with_retries,
)
from app.integrations.providers.mock import MockAdapter
from app.integrations.providers.registry import build_adapter

REQ = GenerationRequest(model="m", messages=[ChatMessage("system", "Be brief."), ChatMessage("user", "Hi")], temperature=0.2, max_tokens=50)


def adapter(provider: str, handler, **cfg):  # type: ignore[no-untyped-def]
    return build_adapter(ProviderConfig(provider=provider, api_key="sk-test-key-123456", max_retries=cfg.pop("max_retries", 0), **cfg),
                         transport=httpx.MockTransport(handler))


async def test_openai_generate_maps_usage_and_payload() -> None:
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers["authorization"]
        seen["body"] = json.loads(request.content)
        return httpx.Response(200, json={"id": "c1", "model": "gpt-4o-2024", "choices": [{"message": {"content": "Hello!"}, "finish_reason": "stop"}],
                                          "usage": {"prompt_tokens": 12, "completion_tokens": 3}})

    res = await adapter("openai", handler).generate(REQ)
    assert res.text == "Hello!" and res.usage.input_tokens == 12 and res.usage.output_tokens == 3 and res.model == "gpt-4o-2024"
    assert seen["url"].endswith("/v1/chat/completions") and seen["auth"] == "Bearer sk-test-key-123456"
    assert seen["body"]["messages"][0] == {"role": "system", "content": "Be brief."} and seen["body"]["max_tokens"] == 50


async def test_anthropic_moves_system_prompt_and_parses_blocks() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["system"] == "Be brief." and all(m["role"] != "system" for m in body["messages"])
        assert request.headers["x-api-key"] == "sk-test-key-123456" and request.headers["anthropic-version"]
        return httpx.Response(200, json={"id": "m1", "model": "claude-x", "content": [{"type": "text", "text": "Hi "}, {"type": "text", "text": "there"}],
                                          "stop_reason": "end_turn", "usage": {"input_tokens": 9, "output_tokens": 2}})

    res = await adapter("anthropic", handler).generate(REQ)
    assert res.text == "Hi there" and res.usage.total_tokens == 11 and res.finish_reason == "end_turn"


async def test_gemini_uses_header_auth_and_system_instruction() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        assert "key=" not in str(request.url), "API key must not be placed in the URL"
        assert request.headers["x-goog-api-key"] == "sk-test-key-123456"
        body = json.loads(request.content)
        assert body["systemInstruction"]["parts"][0]["text"] == "Be brief."
        assert body["generationConfig"]["maxOutputTokens"] == 50
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "Yo"}]}, "finishReason": "STOP"}],
                                          "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 1}})

    res = await adapter("gemini", handler).generate(REQ)
    assert res.text == "Yo" and res.usage.input_tokens == 5


async def test_ollama_generate_and_stream() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["stream"]:
            lines = [{"message": {"content": "Hel"}}, {"message": {"content": "lo"}}, {"done": True, "prompt_eval_count": 4, "eval_count": 2, "done_reason": "stop"}]
            return httpx.Response(200, content="\n".join(json.dumps(x) for x in lines))
        return httpx.Response(200, json={"model": "llama3", "message": {"content": "Hello"}, "prompt_eval_count": 4, "eval_count": 2, "done": True})

    a = adapter("ollama", handler)
    assert (await a.generate(REQ)).text == "Hello"
    streamed = await a.generate_via_stream(REQ)
    assert streamed.text == "Hello" and streamed.usage.output_tokens == 2 and streamed.time_to_first_token_ms is not None


async def test_openai_sse_stream() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        events = [
            {"choices": [{"delta": {"content": "A"}}]},
            {"choices": [{"delta": {"content": "B"}, "finish_reason": "stop"}]},
            {"choices": [], "usage": {"prompt_tokens": 3, "completion_tokens": 2}},
        ]
        body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
        return httpx.Response(200, content=body, headers={"content-type": "text/event-stream"})

    res = await adapter("openai", handler).generate_via_stream(REQ)
    assert res.text == "AB" and res.usage.input_tokens == 3 and res.finish_reason == "stop"


@pytest.mark.parametrize(("status", "exc"), [(401, ProviderAuthError), (429, ProviderRateLimitError), (503, ProviderUnavailableError), (504, ProviderTimeoutError)])
async def test_error_classification(status: int, exc: type) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, json={"error": {"message": "nope"}})

    with pytest.raises(exc) as info:
        await adapter("openai", handler).generate(REQ)
    assert info.value.status_code == status and str(info.value) == "nope"


async def test_retries_retryable_errors_then_succeeds() -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] < 3:
            return httpx.Response(429, json={"error": {"message": "slow down"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "ok"}}], "usage": {}})

    a = adapter("openai", handler, max_retries=3)
    import app.integrations.providers.base as base

    async def no_sleep(_: float) -> None:
        return None

    orig = base.with_retries

    async def fast(fn, *, max_retries, **_):  # type: ignore[no-untyped-def]
        return await orig(fn, max_retries=max_retries, sleep=no_sleep)

    base.with_retries = fast  # type: ignore[assignment]
    try:
        res = await a.generate(REQ)
    finally:
        base.with_retries = orig  # type: ignore[assignment]
    assert res.text == "ok" and calls["n"] == 3


async def test_auth_errors_not_retried() -> None:
    calls = {"n": 0}

    async def fn() -> None:
        calls["n"] += 1
        raise ProviderAuthError("bad key", provider="x")

    with pytest.raises(ProviderAuthError):
        await with_retries(fn, max_retries=5)
    assert calls["n"] == 1


async def test_network_timeout_maps_to_timeout_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    with pytest.raises(ProviderTimeoutError):
        await adapter("openai", handler).generate(REQ)


async def test_health_check_reports_failure_without_raising() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "invalid key"}})

    health = await adapter("anthropic", handler).health_check()
    assert not health.ok and "authentication" in health.message


async def test_mock_adapter_is_deterministic_and_profiled() -> None:
    mock = MockAdapter(ProviderConfig(provider="mock"))
    req = GenerationRequest(model="mock-large", messages=[ChatMessage("user", "Context: The sky is blue. Grass is green.\nQuestion: What color is the sky?")])
    a, b = await mock.generate(req), await mock.generate(req)
    assert a.text == b.text and a.simulated and a.latency_ms == b.latency_ms
    assert "sky is blue" in a.text.lower()
    small = await mock.generate(GenerationRequest(model="mock-small", messages=req.messages))
    assert small.latency_ms < a.latency_ms
    labels = await mock.generate(GenerationRequest(model="mock-large", messages=[ChatMessage("system", "Classify as one of: positive, negative, neutral"), ChatMessage("user", "I love it, amazing")]))
    assert labels.text in {"positive", "negative", "neutral"}
