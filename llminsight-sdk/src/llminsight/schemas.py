"""Wire format sent to ``POST /api/v1/traces/batch`` and JSON-safe serialization helpers."""

from __future__ import annotations

import dataclasses
import datetime as dt
import enum
import math
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

SPAN_TYPES = ("llm", "retrieval", "tool", "agent", "embedding", "database", "custom")

MAX_STRING = 32_000  # characters kept per string value; the server truncates further if configured
MAX_ITEMS = 500  # list/dict entries kept per container
MAX_DEPTH = 12


def utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def iso(value: dt.datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=dt.timezone.utc)
    return value.isoformat()


def to_jsonable(value: Any, _depth: int = 0) -> Any:
    """Convert arbitrary Python objects into bounded JSON-compatible data. Never raises."""
    try:
        if value is None or isinstance(value, (bool, int)):
            return value
        if isinstance(value, float):
            return value if math.isfinite(value) else str(value)
        if isinstance(value, str):
            return value if len(value) <= MAX_STRING else value[:MAX_STRING] + f"…[truncated {len(value) - MAX_STRING} chars]"
        if _depth >= MAX_DEPTH:
            return f"<{type(value).__name__}: max depth>"
        if isinstance(value, (bytes, bytearray)):
            return f"<{len(value)} bytes>"
        if isinstance(value, (dt.datetime, dt.date)):
            return value.isoformat()
        if isinstance(value, (uuid.UUID, enum.Enum)):
            return str(value.value if isinstance(value, enum.Enum) else value)
        if isinstance(value, Mapping):
            items = list(value.items())[:MAX_ITEMS]
            return {str(k): to_jsonable(v, _depth + 1) for k, v in items}
        if isinstance(value, (list, tuple, set, frozenset)):
            return [to_jsonable(v, _depth + 1) for v in list(value)[:MAX_ITEMS]]
        # pydantic v2 / v1 models (OpenAI and Anthropic SDK responses are pydantic models)
        for method in ("model_dump", "dict"):
            fn = getattr(value, method, None)
            if callable(fn):
                try:
                    return to_jsonable(fn(), _depth + 1)
                except Exception:  # noqa: BLE001 - fall through to the next strategy
                    pass
        if dataclasses.is_dataclass(value) and not isinstance(value, type):
            return to_jsonable(dataclasses.asdict(value), _depth + 1)
        text = repr(value)
        return text if len(text) <= 1000 else text[:1000] + "…"
    except Exception:  # noqa: BLE001 - serialization must never break the host application
        return f"<unserializable {type(value).__name__}>"


@dataclass
class SpanRecord:
    span_id: str
    trace_id: str
    name: str
    type: str = "custom"
    parent_span_id: str | None = None
    start_time: dt.datetime = field(default_factory=utcnow)
    end_time: dt.datetime | None = None
    provider: str | None = None
    model: str | None = None
    input: Any = None
    output: Any = None
    time_to_first_token_ms: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    status: str = "ok"
    error: dict[str, Any] | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_wire(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "span_id": self.span_id,
            "parent_span_id": self.parent_span_id,
            "name": self.name[:300] or "span",
            "type": self.type if self.type in SPAN_TYPES else "custom",
            "start_time": iso(self.start_time),
            "end_time": iso(self.end_time),
            "status": self.status,
            "metadata": to_jsonable(self.metadata),
        }
        optional = {
            "provider": self.provider,
            "model": self.model,
            "input": to_jsonable(self.input),
            "output": to_jsonable(self.output),
            "time_to_first_token_ms": self.time_to_first_token_ms,
            "input_tokens": self.input_tokens,
            "output_tokens": self.output_tokens,
            "error": self.error,
        }
        out.update({k: v for k, v in optional.items() if v is not None})
        return out


@dataclass
class TraceAttributes:
    """Trace-level fields; merged server-side across partial flushes of the same trace."""

    name: str | None = None
    name_explicit: bool = False
    session_id: str | None = None
    user_id: str | None = None
    request_id: str | None = None
    environment: str = "production"
    tags: set[str] = field(default_factory=set)
    metadata: dict[str, Any] = field(default_factory=dict)
    input: Any = None
    output: Any = None
    prompt_version_id: str | None = None

    def to_wire(self, trace_id: str, spans: list[SpanRecord]) -> dict[str, Any]:
        out: dict[str, Any] = {
            "trace_id": trace_id,
            "name": (self.name or (spans[0].name if spans else "trace"))[:300],
            "environment": self.environment,
            "tags": sorted(self.tags)[:50],
            "metadata": to_jsonable(self.metadata),
            "spans": [s.to_wire() for s in spans],
        }
        optional = {
            "session_id": self.session_id,
            "user_id": self.user_id,
            "request_id": self.request_id,
            "input": to_jsonable(self.input),
            "output": to_jsonable(self.output),
            "prompt_version_id": self.prompt_version_id,
        }
        out.update({k: v for k, v in optional.items() if v is not None})
        if not spans:
            out["start_time"] = iso(utcnow())
        return out
