"""OpenAI (and OpenAI-compatible: Ollama, vLLM, LM Studio, Together...) chat-completions instrumentation.

    from openai import OpenAI
    from llminsight.integrations.openai import instrument_openai

    client = instrument_openai(OpenAI())
    client.chat.completions.create(model="gpt-4o-mini", messages=[...])            # traced
    client.chat.completions.create(model="gpt-4o-mini", messages=[...], stream=True)  # traced, TTFT recorded

Works with ``OpenAI`` and ``AsyncOpenAI`` instances. For streams, ``stream_options={"include_usage": True}``
is added when you did not set ``stream_options`` yourself, so the final chunk carries token usage.
"""

from __future__ import annotations

import functools
import inspect
from typing import Any

from llminsight.client import LLMInsight, get_client
from llminsight.integrations._common import StreamProxy, get, params_of
from llminsight.span import Span


def _start(client: LLMInsight | None, name: str, provider: str, kwargs: dict[str, Any]) -> Span:
    c = client or get_client()
    return c.start_span(
        name,
        type="llm",
        provider=provider,
        model=kwargs.get("model"),
        input={"messages": kwargs.get("messages"), **({"tools": kwargs["tools"]} if kwargs.get("tools") else {})},
        metadata={"params": params_of(kwargs), "streaming": bool(kwargs.get("stream"))},
    )


def _record_response(span: Span, response: Any) -> None:
    choices = get(response, "choices") or []
    first = choices[0] if choices else None
    message = get(first, "message")
    tool_calls = get(message, "tool_calls")
    span.set_output(get(message, "content") if not tool_calls else {"content": get(message, "content"), "tool_calls": tool_calls})
    usage = get(response, "usage")
    span.set_usage(get(usage, "prompt_tokens"), get(usage, "completion_tokens"))
    span.set_model(get(response, "model"))
    span.set_metadata(finish_reason=get(first, "finish_reason"), response_id=get(response, "id"))


def _stream_handlers() -> tuple[Any, Any]:
    state: dict[str, Any] = {"parts": [], "finish": None, "model": None, "usage": None}

    def on_chunk(span: Span, chunk: Any) -> None:
        state["model"] = get(chunk, "model") or state["model"]
        if get(chunk, "usage"):
            state["usage"] = get(chunk, "usage")
        for choice in get(chunk, "choices") or []:
            delta = get(choice, "delta")
            text = get(delta, "content")
            if text:
                span.record_first_token()
                state["parts"].append(text)
            if get(choice, "finish_reason"):
                state["finish"] = get(choice, "finish_reason")

    def on_done(span: Span) -> None:
        span.set_output("".join(state["parts"]))
        span.set_model(state["model"])
        if state["usage"] is not None:
            span.set_usage(get(state["usage"], "prompt_tokens"), get(state["usage"], "completion_tokens"))
        span.set_metadata(finish_reason=state["finish"])

    return on_chunk, on_done


def instrument_openai(openai_client: Any, *, client: LLMInsight | None = None, provider: str = "openai", name: str = "openai.chat.completions") -> Any:
    """Patch ``openai_client.chat.completions.create`` in place (idempotent) and return the client."""
    completions = openai_client.chat.completions
    original = completions.create
    if getattr(original, "__llminsight__", False):
        return openai_client

    def prepare(kwargs: dict[str, Any]) -> None:
        if kwargs.get("stream") and "stream_options" not in kwargs:
            kwargs["stream_options"] = {"include_usage": True}

    if inspect.iscoroutinefunction(original):

        @functools.wraps(original)
        async def acreate(*args: Any, **kwargs: Any) -> Any:
            span = _start(client, name, provider, kwargs)
            prepare(kwargs)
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
            span = _start(client, name, provider, kwargs)
            prepare(kwargs)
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
    completions.create = wrapper
    return openai_client
