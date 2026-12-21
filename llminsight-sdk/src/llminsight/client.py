"""The SDK client: configuration, span creation, sampling, redaction hooks and delivery."""

from __future__ import annotations

import atexit
import hashlib
import logging
import os
import secrets
import threading
import weakref
from collections.abc import Callable
from typing import Any

import httpx

from llminsight.context import current_span
from llminsight.schemas import SpanRecord, TraceAttributes, to_jsonable
from llminsight.span import _UNSET, Span, TraceBuffer
from llminsight.transport import HttpTransport, Transport

logger = logging.getLogger("llminsight")
logger.addHandler(logging.NullHandler())

DEFAULT_HOST = "http://127.0.0.1:8000"  # not "localhost": on Windows that tries IPv6 ::1 first (~2 s per connection)

_clients: weakref.WeakSet[LLMInsight] = weakref.WeakSet()


def new_trace_id() -> str:
    return secrets.token_hex(16)


def new_span_id() -> str:
    return secrets.token_hex(8)


def _env_bool(name: str) -> bool | None:
    value = os.environ.get(name)
    if value is None:
        return None
    return value.strip().lower() in ("1", "true", "yes", "on")


class LLMInsight:
    """Tracing client.

    Configuration falls back to environment variables: ``LLMINSIGHT_API_KEY``, ``LLMINSIGHT_HOST``,
    ``LLMINSIGHT_ENVIRONMENT``, ``LLMINSIGHT_ENABLED``, ``LLMINSIGHT_SAMPLE_RATE``.

    Without an API key (and without an explicit ``transport``) the client is disabled: every span is a
    cheap no-op, so instrumented code runs unchanged.
    """

    def __init__(
        self,
        api_key: str | None = None,
        host: str | None = None,
        *,
        environment: str | None = None,
        release: str | None = None,
        enabled: bool | None = None,
        sample_rate: float | None = None,
        capture_content: bool = True,
        redact: Callable[[Any], Any] | None = None,
        flush_at: int = 50,
        flush_interval: float = 1.0,
        max_queue_size: int = 10_000,
        timeout: float = 10.0,
        max_retries: int = 5,
        transport: Transport | None = None,
        http_client: httpx.Client | None = None,
        spool_dir: str | None = None,
    ) -> None:
        self.api_key = api_key or os.environ.get("LLMINSIGHT_API_KEY")
        self.host = (host or os.environ.get("LLMINSIGHT_HOST") or DEFAULT_HOST).rstrip("/")
        self.environment = environment or os.environ.get("LLMINSIGHT_ENVIRONMENT") or "production"
        self.release = release or os.environ.get("LLMINSIGHT_RELEASE")
        rate = sample_rate if sample_rate is not None else float(os.environ.get("LLMINSIGHT_SAMPLE_RATE", "1.0"))
        self.sample_rate = min(1.0, max(0.0, rate))
        self.capture_content = capture_content
        self.redact = redact
        env_enabled = _env_bool("LLMINSIGHT_ENABLED")
        wanted = enabled if enabled is not None else (env_enabled if env_enabled is not None else True)

        self._transport: Transport | None = None
        if wanted and transport is not None:
            self._transport = transport
        elif wanted and self.api_key:
            self._transport = HttpTransport(
                self.host,
                self.api_key,
                flush_at=flush_at,
                flush_interval=flush_interval,
                max_queue_size=max_queue_size,
                timeout=timeout,
                max_retries=max_retries,
                http_client=http_client,
                spool_dir=spool_dir,
            )
        elif wanted:
            logger.warning("llminsight: no API key configured (LLMINSIGHT_API_KEY); tracing is disabled")
        self._shutdown = False
        self._lock = threading.Lock()
        _clients.add(self)

    # ── state ───────────────────────────────────────────────────────────────
    @property
    def enabled(self) -> bool:
        return self._transport is not None and not self._shutdown

    @property
    def transport(self) -> Transport | None:
        return self._transport

    def stats(self) -> dict[str, int]:
        stats = getattr(self._transport, "stats", None)
        return stats.as_dict() if stats is not None else {}

    # ── spans ───────────────────────────────────────────────────────────────
    def _sampled(self, trace_id: str) -> bool:
        if self.sample_rate >= 1.0:
            return True
        if self.sample_rate <= 0.0:
            return False
        # Deterministic on the trace id, so every service makes the same decision for one trace.
        bucket = int(hashlib.sha256(trace_id.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
        return bucket < self.sample_rate

    def start_span(
        self,
        name: str,
        *,
        type: str = "custom",
        parent: Span | None = _UNSET,
        trace_id: str | None = None,
        parent_span_id: str | None = None,
        input: Any = None,
        model: str | None = None,
        provider: str | None = None,
        metadata: dict[str, Any] | None = None,
        **trace_fields: Any,
    ) -> Span:
        """Create and start a span (not activated in the current context: use ``with`` for that).

        Parent resolution: explicit ``parent`` > the active span in this context > a remote parent given by
        ``trace_id``/``parent_span_id`` (e.g. from a ``traceparent`` header) > a new trace.
        Extra keyword arguments (session_id, user_id, tags, ...) are applied to the trace.
        """
        if parent is _UNSET:
            parent = current_span()
        record = SpanRecord(span_id=new_span_id(), trace_id="", name=str(name or "span")[:300], type=type)
        record.input, record.model, record.provider = input, model, provider
        if metadata:
            record.metadata.update(metadata)

        buffer: TraceBuffer | None
        if parent is not None:
            record.trace_id = parent.trace_id
            record.parent_span_id = parent.span_id
            buffer = parent._trace  # None when the parent is not recording: children inherit that decision
        else:
            record.trace_id = trace_id or new_trace_id()
            record.parent_span_id = parent_span_id
            buffer = None
            if self.enabled and self._sampled(record.trace_id):
                attrs = TraceAttributes(name=record.name, environment=self.environment)
                if self.release:
                    attrs.metadata["release"] = self.release
                buffer = TraceBuffer(record.trace_id, attrs)
                buffer.root_span_id = record.span_id
        if buffer is not None and not self.enabled:
            buffer = None
        span = Span(self, record, buffer)
        if buffer is not None:
            buffer.opened()
            if trace_fields:
                span.update_trace(**trace_fields)
        return span

    def trace(self, name: str, **fields: Any) -> Span:
        """Start a new root span (a new trace), ignoring any active span. Use with ``with``."""
        return self.start_span(name, parent=None, type=fields.pop("type", "agent"), **fields)

    def span(self, name: str, **fields: Any) -> Span:
        """Start a span under the active span (or a new trace). Use with ``with``/``async with``."""
        return self.start_span(name, **fields)

    def observe(self, func: Callable[..., Any] | None = None, **options: Any) -> Any:
        from llminsight.decorators import observe

        return observe(func, client=self, **options)

    def update_current_trace(self, **fields: Any) -> None:
        span = current_span()
        if span is not None:
            span.update_trace(**fields)

    # ── delivery ────────────────────────────────────────────────────────────
    def _submit(self, payload: dict[str, Any]) -> None:
        transport = self._transport
        if transport is None or self._shutdown:
            return
        try:
            transport.enqueue(self._prepare(payload))
        except Exception:  # noqa: BLE001
            self._log_internal_error("enqueue")

    def _prepare(self, payload: dict[str, Any]) -> dict[str, Any]:
        def scrub(value: Any) -> Any:
            if self.redact is None:
                return value
            try:
                return to_jsonable(self.redact(value))
            except Exception:  # noqa: BLE001 - a failing redactor must not leak data: drop the value instead
                return "[redaction failed]"

        targets = [payload, *payload["spans"]]
        for item in targets:
            for key in ("input", "output"):
                if key in item:
                    if not self.capture_content:
                        item.pop(key)
                    else:
                        item[key] = scrub(item[key])
            if item.get("metadata"):
                item["metadata"] = scrub(item["metadata"])
        return payload

    def flush(self, timeout: float | None = 10.0) -> bool:
        """Send everything recorded so far. Call before a short-lived process exits (atexit does this too)."""
        if self._transport is None:
            return True
        return self._transport.flush(timeout)

    def shutdown(self, timeout: float | None = 10.0) -> None:
        with self._lock:
            if self._shutdown:
                return
            self._shutdown = True
        if self._transport is not None:
            self._transport.shutdown(timeout)

    def _log_internal_error(self, where: str) -> None:
        logger.debug("llminsight: internal error in %s", where, exc_info=True)


@atexit.register
def _shutdown_all() -> None:
    for client in list(_clients):
        try:
            client.shutdown(timeout=5.0)
        except Exception:  # noqa: BLE001
            pass


# ── module-level default client ─────────────────────────────────────────────
_default: LLMInsight | None = None
_default_lock = threading.Lock()


def init(**options: Any) -> LLMInsight:
    """Configure the default client used by ``observe``, ``trace``, ``span`` and the integrations."""
    global _default
    with _default_lock:
        if _default is not None:
            _default.shutdown(timeout=5.0)
        _default = LLMInsight(**options)
        return _default


def get_client() -> LLMInsight:
    """The default client; created lazily from environment variables on first use."""
    global _default
    if _default is None:
        with _default_lock:
            if _default is None:
                _default = LLMInsight()
    return _default


def _set_default(client: LLMInsight | None) -> None:
    global _default
    _default = client
