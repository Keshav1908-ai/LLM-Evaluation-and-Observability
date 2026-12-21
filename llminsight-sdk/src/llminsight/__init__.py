"""LLMInsight Python SDK.

Quick start::

    import llminsight
    llminsight.init(api_key="lli_...", host="http://127.0.0.1:8000", environment="development")

    @llminsight.observe(type="retrieval")
    def retrieve(query: str) -> list[str]: ...

    with llminsight.trace("answer-question", user_id="u-42") as t:
        docs = retrieve("refund policy")
        with llminsight.span("generate", type="llm", model="gpt-4o-mini", provider="openai") as s:
            s.set_usage(input_tokens=812, output_tokens=96)
"""

from __future__ import annotations

from typing import Any

from llminsight._version import __version__
from llminsight.client import LLMInsight, get_client, init
from llminsight.context import current_span, get_traceparent, parse_traceparent
from llminsight.decorators import observe
from llminsight.span import Span
from llminsight.transport import HttpTransport, MemoryTransport


def trace(name: str, **fields: Any) -> Span:
    """Start a new trace (root span) on the default client. Use as a context manager."""
    return get_client().trace(name, **fields)


def span(name: str, **fields: Any) -> Span:
    """Start a span under the active span on the default client. Use as a context manager."""
    return get_client().span(name, **fields)


def update_current_trace(**fields: Any) -> None:
    """Set session_id, user_id, tags, metadata, input/output... on the trace of the active span."""
    get_client().update_current_trace(**fields)


def flush(timeout: float | None = 10.0) -> bool:
    return get_client().flush(timeout)


def shutdown(timeout: float | None = 10.0) -> None:
    get_client().shutdown(timeout)


__all__ = [
    "HttpTransport",
    "LLMInsight",
    "MemoryTransport",
    "Span",
    "__version__",
    "current_span",
    "flush",
    "get_client",
    "get_traceparent",
    "init",
    "observe",
    "parse_traceparent",
    "shutdown",
    "span",
    "trace",
    "update_current_trace",
]
