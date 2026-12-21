"""Active-span propagation with contextvars (correct across threads started via contextvars.copy_context and asyncio tasks)."""

from __future__ import annotations

import contextvars
import re
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from llminsight.span import Span

_active_span: contextvars.ContextVar[Span | None] = contextvars.ContextVar("llminsight_active_span", default=None)

_TRACEPARENT = re.compile(r"^00-([0-9a-f]{32})-([0-9a-f]{16})-[0-9a-f]{2}$")


def current_span() -> Span | None:
    """The innermost span open in the current context, if any."""
    return _active_span.get()


def set_active(span: Span | None) -> contextvars.Token[Span | None]:
    return _active_span.set(span)


def reset_active(token: contextvars.Token[Span | None]) -> None:
    try:
        _active_span.reset(token)
    except ValueError:
        # Token created in a different context (e.g. a generator resumed elsewhere): fall back to a plain set.
        _active_span.set(None)


def parse_traceparent(header: str | None) -> tuple[str, str] | None:
    """Parse a W3C ``traceparent`` header into (trace_id, parent_span_id)."""
    if not header:
        return None
    m = _TRACEPARENT.match(header.strip().lower())
    if not m or set(m.group(1)) == {"0"} or set(m.group(2)) == {"0"}:
        return None
    return m.group(1), m.group(2)


def get_traceparent() -> str | None:
    """W3C ``traceparent`` for the current span, to propagate the trace to a downstream service."""
    span = current_span()
    if span is None or not span.is_recording:
        return None
    return f"00-{span.trace_id}-{span.span_id}-01"
