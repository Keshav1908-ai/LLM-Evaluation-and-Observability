"""Anthropic Messages API instrumentation.

    from anthropic import Anthropic
    from llminsight.integrations.anthropic import instrument_anthropic

    client = instrument_anthropic(Anthropic())
    client.messages.create(model="claude-haiku-4-5", max_tokens=512, messages=[...])               # traced
    client.messages.create(model="claude-haiku-4-5", max_tokens=512, messages=[...], stream=True)  # traced

Works with ``Anthropic`` and ``AsyncAnthropic``. Streaming usage comes from the ``message_start`` and
``message_delta`` events; time-to-first-token from the first text delta.
"""

from __future__ import annotations

import functools
import inspect
from typing import Any

from llminsight.client import LLMInsight, get_client
from llminsight.integrations._common import StreamProxy, get, params_of
from llminsight.span import Span


def _start(client: LLMInsight | None, name: str, kwargs: dict[str, Any]) -> Span:
    c = client or get_client()
    payload: dict[str, Any] = {"messages": kwargs.get("messages")}
    if kwargs.get("system") is not None:
        payload["system"] = kwargs["system"]
    if kwargs.get("tools"):
        payload["tools"] = kwargs["tools"]
    return c.start_span(
        name,
        type="llm",
        provider="anthropic",
        model=kwargs.get("model"),
        input=payload,
        metadata={"params": params_of(kwargs), "streaming": bool(kwargs.get("stream"))},
    )


def _text_of(content: Any) -> Any:
    blocks = content or []
    texts = [get(b, "text") for b in blocks if get(b, "type") == "text"]
    others = [b for b in blocks if get(b, "type") != "text"]
    text = "".join(t for t in texts if t)
    return text if not others else {"text": text, "blocks": others}


def _record_response(span: Span, response: Any) -> None:
    span.set_output(_text_of(get(response, "content")))
    usage = get(response, "usage")
    span.set_usage(get(usage, "input_tokens"), get(usage, "output_tokens"))
    span.set_model(get(response, "model"))
    span.set_metadata(stop_reason=get(response, "stop_reason"), response_id=get(response, "id"))
    cache_read = get(usage, "cache_read_input_tokens")
    if cache_read:
        span.set_metadata(cache_read_input_tokens=cache_read)


def _stream_handlers() -> tuple[Any, Any]:
    state: dict[str, Any] = {"parts": [], "in": None, "out": None, "stop": None, "model": None}

    def on_chunk(span: Span, event: Any) -> None:
        kind = get(event, "type")
        if kind == "message_start":
            message = get(event, "message")
            state["model"] = get(message, "model")
            state["in"] = get(get(message, "usage"), "input_tokens")
        elif kind == "content_block_delta":
            delta = get(event, "delta")
            if get(delta, "type") == "text_delta" and get(delta, "text"):
                span.record_first_token()
                state["parts"].append(get(delta, "text"))
        elif kind == "message_delta":
            state["out"] = get(get(event, "usage"), "output_tokens") or state["out"]
            state["stop"] = get(get(event, "delta"), "stop_reason") or state["stop"]

    def on_done(span: Span) -> None:
        span.set_output("".join(state["parts"]))
        span.set_model(state["model"])
        span.set_usage(state["in"], state["out"])
        span.set_metadata(stop_reason=state["stop"])

    return on_chunk, on_done


def instrument_anthropic(anthropic_client: Any, *, client: LLMInsight | None = None, name: str = "anthropic.messages") -> Any:
    """Patch ``anthropic_client.messages.create`` in place (idempotent) and return the client."""
    messages = anthropic_client.messages
    original = messages.create
    if getattr(original, "__llminsight__", False):
        return anthropic_client

    if inspect.iscoroutinefunction(original):

        @functools.wraps(original)
        async def acreate(*args: Any, **kwargs: Any) -> Any:
            span = _start(client, name, kwargs)
            try:
                result = await original(*args, **kwargs)
            except BaseException as exc:
                span.record_exception(exc)
                span.end()
                raise
            if kwargs.get("stream"):
                on_chunk, on_done = _stream_handlers()
                return StreamProxy(result, span, on_chunk, on_done)
            _record_response(span, result)
            span.end()
            return result

        wrapper: Any = acreate
    else:

        @functools.wraps(original)
        def create(*args: Any, **kwargs: Any) -> Any:
            span = _start(client, name, kwargs)
            try:
                result = original(*args, **kwargs)
            except BaseException as exc:
                span.record_exception(exc)
                span.end()
                raise
            if kwargs.get("stream"):
                on_chunk, on_done = _stream_handlers()
                return StreamProxy(result, span, on_chunk, on_done)
            _record_response(span, result)
            span.end()
            return result

        wrapper = create

    wrapper.__llminsight__ = True
    messages.create = wrapper
    return anthropic_client
