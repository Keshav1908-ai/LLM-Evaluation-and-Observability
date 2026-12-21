"""Spans: the unit of work recorded by the SDK (an LLM call, a retrieval, a tool call, an agent step...)."""

from __future__ import annotations

import threading
import traceback
from typing import TYPE_CHECKING, Any

from llminsight.context import reset_active, set_active
from llminsight.schemas import SpanRecord, TraceAttributes, utcnow

if TYPE_CHECKING:
    import contextvars

    from llminsight.client import LLMInsight

_UNSET: Any = object()


class TraceBuffer:
    """Spans of one trace that finished in this process and have not been sent yet.

    The buffer is flushed when every locally open span of the trace has ended. Spans that end later
    (e.g. a background task outliving its request) are sent in a follow-up payload; the server merges
    payloads with the same trace_id idempotently.
    """

    def __init__(self, trace_id: str, attrs: TraceAttributes) -> None:
        self.trace_id = trace_id
        self.attrs = attrs
        self.root_span_id: str | None = None
        self.root_status: str | None = None
        self._spans: list[SpanRecord] = []
        self._open = 0
        self._lock = threading.Lock()

    def opened(self) -> None:
        with self._lock:
            self._open += 1

    def closed(self, record: SpanRecord) -> dict[str, Any] | None:
        with self._lock:
            self._spans.append(record)
            self._open -= 1
            if self._open > 0:
                return None
            spans, self._spans = self._spans, []
        payload = self.attrs.to_wire(self.trace_id, spans)
        # The trace's input/output default to those of its root span.
        root = next((s for s in payload["spans"] if s["span_id"] == self.root_span_id), None)
        if root is not None:
            self.root_status = root["status"]
            for key in ("input", "output"):
                if key not in payload and key in root:
                    payload[key] = root[key]
        # The trace's status follows its root span: a child error that the code recovered from (e.g. a
        # retried tool call) is still counted in the trace's error_count but does not fail the trace.
        if self.root_status is not None:
            payload["status"] = self.root_status
        return payload


class Span:
    """A timed operation. Use as a (async) context manager, or call :meth:`end` explicitly.

    Every method is safe to call on a non-recording span (SDK disabled or trace not sampled) and
    nothing here raises into the host application.
    """

    def __init__(self, client: LLMInsight, record: SpanRecord, trace: TraceBuffer | None) -> None:
        self._client = client
        self._record = record
        self._trace = trace
        self._ended = False
        self._tokens: list[contextvars.Token[Span | None]] = []

    # ── identity ────────────────────────────────────────────────────────────
    @property
    def span_id(self) -> str:
        return self._record.span_id

    @property
    def trace_id(self) -> str:
        return self._record.trace_id

    @property
    def name(self) -> str:
        return self._record.name

    @property
    def is_recording(self) -> bool:
        return self._trace is not None

    @property
    def ended(self) -> bool:
        return self._ended

    # ── data ────────────────────────────────────────────────────────────────
    def set_input(self, value: Any) -> Span:
        self._record.input = value
        return self

    def set_output(self, value: Any) -> Span:
        self._record.output = value
        return self

    def set_model(self, model: str | None, provider: str | None = None) -> Span:
        if model:
            self._record.model = str(model)[:200]
        if provider:
            self._record.provider = str(provider)[:40]
        return self

    def set_usage(self, input_tokens: int | None = None, output_tokens: int | None = None) -> Span:
        """Token counts as reported by the provider (the server prices them with versioned model pricing)."""
        if input_tokens is not None:
            self._record.input_tokens = max(0, int(input_tokens))
        if output_tokens is not None:
            self._record.output_tokens = max(0, int(output_tokens))
        return self

    def set_metadata(self, **values: Any) -> Span:
        self._record.metadata.update(values)
        return self

    def set_name(self, name: str) -> Span:
        self._record.name = name
        if self._trace is not None and self._trace.root_span_id == self.span_id and not self._trace.attrs.name_explicit:
            self._trace.attrs.name = name
        return self

    def record_first_token(self) -> Span:
        """Mark the time-to-first-token for streaming calls (only the first call counts)."""
        if self._record.time_to_first_token_ms is None:
            delta = utcnow() - self._record.start_time
            self._record.time_to_first_token_ms = max(0, int(delta.total_seconds() * 1000))
        return self

    def record_exception(self, exc: BaseException, category: str | None = None) -> Span:
        self._record.status = "error"
        self._record.error = {
            "type": type(exc).__name__,
            "message": str(exc)[:10_000],
            "category": category or _categorize(exc),
            "stack": "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))[-20_000:],
        }
        return self

    def set_error(self, message: str, *, type: str | None = None, category: str | None = None) -> Span:
        self._record.status = "error"
        self._record.error = {"type": type, "message": message[:10_000], "category": category}
        return self

    def update_trace(
        self,
        *,
        name: str | None = None,
        session_id: str | None = None,
        user_id: str | None = None,
        request_id: str | None = None,
        tags: list[str] | None = None,
        metadata: dict[str, Any] | None = None,
        input: Any = _UNSET,
        output: Any = _UNSET,
        prompt_version_id: str | None = None,
        environment: str | None = None,
    ) -> Span:
        """Set trace-level attributes (session, user, tags...) from anywhere inside the trace."""
        if self._trace is None:
            return self
        a = self._trace.attrs
        if name:
            a.name = name
            a.name_explicit = True
        a.session_id = session_id or a.session_id
        a.user_id = user_id or a.user_id
        a.request_id = request_id or a.request_id
        a.prompt_version_id = prompt_version_id or a.prompt_version_id
        a.environment = environment or a.environment
        if tags:
            a.tags.update(t for t in tags if t)
        if metadata:
            a.metadata.update(metadata)
        if input is not _UNSET:
            a.input = input
        if output is not _UNSET:
            a.output = output
        return self

    # ── children ────────────────────────────────────────────────────────────
    def span(self, name: str, *, type: str = "custom", **fields: Any) -> Span:
        """Start a child span explicitly parented to this span (does not depend on context)."""
        return self._client.start_span(name, type=type, parent=self, **fields)

    # ── lifecycle ───────────────────────────────────────────────────────────
    def end(self, output: Any = _UNSET) -> None:
        if self._ended:
            return
        self._ended = True
        if output is not _UNSET:
            self._record.output = output
        self._record.end_time = utcnow()
        if self._trace is None:
            return
        try:
            payload = self._trace.closed(self._record)
            if payload is not None:
                self._client._submit(payload)
        except Exception:  # noqa: BLE001
            self._client._log_internal_error("span.end")

    def __enter__(self) -> Span:
        self._tokens.append(set_active(self))
        return self

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: Any) -> None:
        if exc is not None and not isinstance(exc, GeneratorExit):
            self.record_exception(exc)
        self.end()
        if self._tokens:
            reset_active(self._tokens.pop())

    async def __aenter__(self) -> Span:
        return self.__enter__()

    async def __aexit__(self, exc_type: type[BaseException] | None, exc: BaseException | None, tb: Any) -> None:
        self.__exit__(exc_type, exc, tb)

    def __repr__(self) -> str:
        return f"<Span {self.name!r} trace={self.trace_id} span={self.span_id} recording={self.is_recording}>"


def _categorize(exc: BaseException) -> str:
    name = type(exc).__name__.lower()
    if "timeout" in name:
        return "timeout"
    if "ratelimit" in name or "rate_limit" in name:
        return "rate_limit"
    if "auth" in name or "permission" in name:
        return "authentication"
    if any(k in name for k in ("api", "connection", "server", "unavailable", "overloaded")):
        return "provider_error"
    if "validation" in name or "value" in name or "type" in name:
        return "validation"
    return "application"
