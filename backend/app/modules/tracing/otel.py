"""OTLP/HTTP trace ingestion (JSON or protobuf, optionally gzip-compressed) mapped onto the internal trace model.

Protobuf bodies (Content-Type: application/x-protobuf) are decoded with opentelemetry-proto and converted to the
OTLP JSON shape, so both encodings share one mapping.

Mapping (OpenTelemetry GenAI semantic conventions where available):
  traceId / spanId / parentSpanId      -> trace_identifier / span_identifier / parent_span_identifier
  startTimeUnixNano / endTimeUnixNano  -> start_time / end_time
  status.code == 2 (ERROR)             -> status "error", status.message -> error.message
  gen_ai.system | gen_ai.provider.name -> provider
  gen_ai.request.model / response.model-> model
  gen_ai.usage.input_tokens (prompt_tokens)   -> input_tokens
  gen_ai.usage.output_tokens (completion_tokens) -> output_tokens
  gen_ai.operation.name / llminsight.span.type -> span type
  gen_ai.prompt / gen_ai.completion / input.value / output.value -> input / output
  session.id, deployment.environment(.name), service.name, llminsight.tags
All other attributes are preserved under metadata.otel_attributes; resource attributes under metadata.otel_resource.
"""

from __future__ import annotations

from collections import defaultdict
from datetime import UTC, datetime
from typing import Any

from fastapi import APIRouter, Request

from app.core.deps import DbSession
from app.core.errors import PayloadTooLargeError, ValidationAppError
from app.modules.tracing.ingestion import TraceIngestionService
from app.modules.tracing.router import Ingest, _check_batch
from app.modules.tracing.schemas import ErrorIn, IngestResult, SpanIn, TraceIn

router = APIRouter(prefix="/otel", tags=["opentelemetry"])

_OP_TO_TYPE = {
    "chat": "llm", "text_completion": "llm", "generate_content": "llm", "completion": "llm",
    "embeddings": "embedding", "embedding": "embedding", "execute_tool": "tool", "invoke_agent": "agent",
    "create_agent": "agent", "retrieval": "retrieval", "retrieve": "retrieval",
}

CONSUMED = {
    "gen_ai.system", "gen_ai.provider.name", "gen_ai.request.model", "gen_ai.response.model",
    "gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens", "gen_ai.usage.prompt_tokens",
    "gen_ai.usage.completion_tokens", "gen_ai.operation.name", "llminsight.span.type", "gen_ai.prompt",
    "gen_ai.completion", "input.value", "output.value", "session.id", "llminsight.session_id",
    "llminsight.tags", "llminsight.environment", "llminsight.ttft_ms",
}


def _value(v: dict[str, Any]) -> Any:
    if "stringValue" in v:
        return v["stringValue"]
    if "intValue" in v:
        return int(v["intValue"])
    if "doubleValue" in v:
        return float(v["doubleValue"])
    if "boolValue" in v:
        return bool(v["boolValue"])
    if "arrayValue" in v:
        return [_value(x) for x in v["arrayValue"].get("values", [])]
    if "kvlistValue" in v:
        return {kv["key"]: _value(kv.get("value", {})) for kv in v["kvlistValue"].get("values", [])}
    return None


def _attrs(items: list[dict[str, Any]] | None) -> dict[str, Any]:
    return {a["key"]: _value(a.get("value", {})) for a in items or [] if "key" in a}


def _ts(nanos: Any) -> datetime | None:
    if nanos in (None, "", 0, "0"):
        return None
    return datetime.fromtimestamp(int(nanos) / 1e9, UTC)


def _hex_id(value: str) -> str:
    """OTLP JSON ids are hex; some exporters emit base64. Normalize to a safe identifier."""
    if all(c in "0123456789abcdefABCDEF" for c in value):
        return value.lower()
    import base64

    try:
        return base64.b64decode(value).hex()
    except Exception as exc:  # noqa: BLE001
        raise ValidationAppError(f"Invalid OTLP id: {value[:40]}") from exc


def otlp_to_traces(payload: dict[str, Any]) -> list[TraceIn]:
    grouped: dict[str, dict[str, Any]] = defaultdict(lambda: {"spans": [], "resource": {}})
    for rs in payload.get("resourceSpans", []):
        resource = _attrs((rs.get("resource") or {}).get("attributes"))
        for ss in rs.get("scopeSpans", rs.get("instrumentationLibrarySpans", [])):
            for sp in ss.get("spans", []):
                trace_id = _hex_id(sp["traceId"])
                grouped[trace_id]["resource"] = resource
                grouped[trace_id]["spans"].append(sp)

    traces: list[TraceIn] = []
    for trace_id, data in grouped.items():
        resource = data["resource"]
        spans_in: list[SpanIn] = []
        session_id = None
        environment = resource.get("deployment.environment.name") or resource.get("deployment.environment") or "production"
        tags: set[str] = set()
        root_name = None
        for sp in data["spans"]:
            attrs = _attrs(sp.get("attributes"))
            session_id = session_id or attrs.get("session.id") or attrs.get("llminsight.session_id")
            environment = attrs.get("llminsight.environment", environment)
            if isinstance(attrs.get("llminsight.tags"), list):
                tags.update(str(t) for t in attrs["llminsight.tags"])
            op = attrs.get("gen_ai.operation.name")
            span_type = attrs.get("llminsight.span.type") or _OP_TO_TYPE.get(str(op), "llm" if attrs.get("gen_ai.request.model") else "custom")
            status = sp.get("status") or {}
            is_error = status.get("code") in (2, "STATUS_CODE_ERROR")
            events = sp.get("events") or []
            exc = next((_attrs(e.get("attributes")) for e in events if e.get("name") == "exception"), None)
            error = None
            if is_error or exc:
                error = ErrorIn(
                    type=(exc or {}).get("exception.type"),
                    message=(exc or {}).get("exception.message") or status.get("message") or "error",
                    stack=(exc or {}).get("exception.stacktrace"),
                    category="otel_status_error",
                )
            parent = sp.get("parentSpanId")
            parent_id = _hex_id(parent) if parent else None
            if parent_id is None:
                root_name = sp.get("name")
            extra = {k: v for k, v in attrs.items() if k not in CONSUMED}
            spans_in.append(
                SpanIn(
                    span_id=_hex_id(sp["spanId"]),
                    parent_span_id=parent_id,
                    name=sp.get("name") or "span",
                    type=span_type if span_type in {"llm", "retrieval", "tool", "agent", "embedding", "database", "custom"} else "custom",
                    provider=attrs.get("gen_ai.provider.name") or attrs.get("gen_ai.system"),
                    model=attrs.get("gen_ai.response.model") or attrs.get("gen_ai.request.model"),
                    input=attrs.get("gen_ai.prompt") or attrs.get("input.value"),
                    output=attrs.get("gen_ai.completion") or attrs.get("output.value"),
                    start_time=_ts(sp.get("startTimeUnixNano")) or datetime.now(UTC),
                    end_time=_ts(sp.get("endTimeUnixNano")),
                    time_to_first_token_ms=attrs.get("llminsight.ttft_ms"),
                    input_tokens=attrs.get("gen_ai.usage.input_tokens", attrs.get("gen_ai.usage.prompt_tokens")),
                    output_tokens=attrs.get("gen_ai.usage.output_tokens", attrs.get("gen_ai.usage.completion_tokens")),
                    status="error" if error else "ok",
                    error=error,
                    metadata={"otel_attributes": extra, "otel_kind": sp.get("kind")} if extra else {"otel_kind": sp.get("kind")},
                )
            )
        traces.append(
            TraceIn(
                trace_id=trace_id,
                name=root_name or (spans_in[0].name if spans_in else "otel-trace"),
                session_id=session_id,
                environment=str(environment)[:60],
                tags=sorted(tags),
                metadata={"otel_resource": resource},
                spans=spans_in,
            )
        )
    return traces


def otlp_protobuf_to_dict(body: bytes) -> dict[str, Any]:
    """Decode an ExportTraceServiceRequest into the OTLP/JSON structure (ids as lowercase hex, as the JSON spec says)."""
    from google.protobuf.json_format import MessageToDict
    from google.protobuf.message import DecodeError
    from opentelemetry.proto.collector.trace.v1.trace_service_pb2 import ExportTraceServiceRequest

    req = ExportTraceServiceRequest()
    try:
        req.ParseFromString(body)
    except DecodeError as exc:
        raise ValidationAppError("Malformed OTLP protobuf body") from exc
    out = MessageToDict(req)
    # MessageToDict renders bytes fields as base64; replace ids with hex taken straight from the message.
    for rs_msg, rs in zip(req.resource_spans, out.get("resourceSpans", []), strict=False):
        for ss_msg, ss in zip(rs_msg.scope_spans, rs.get("scopeSpans", []), strict=False):
            for sp_msg, sp in zip(ss_msg.spans, ss.get("spans", []), strict=False):
                sp["traceId"] = sp_msg.trace_id.hex()
                sp["spanId"] = sp_msg.span_id.hex()
                if sp_msg.parent_span_id:
                    sp["parentSpanId"] = sp_msg.parent_span_id.hex()
                else:
                    sp.pop("parentSpanId", None)
    return out


def _decompress(body: bytes, encoding: str, limit: int) -> bytes:
    encoding = encoding.strip().lower()
    if encoding in ("", "identity"):
        return body
    if encoding != "gzip":
        raise ValidationAppError(f"Unsupported Content-Encoding '{encoding}' (use gzip or none)", code="unsupported_media_type")
    import zlib

    d = zlib.decompressobj(16 + zlib.MAX_WBITS)
    try:
        out = d.decompress(body, limit + 1 if limit else 0)
    except zlib.error as exc:
        raise ValidationAppError("Malformed gzip body") from exc
    if limit and (len(out) > limit or d.unconsumed_tail):
        raise PayloadTooLargeError("Decompressed body is too large")
    return out


@router.post("/v1/traces", response_model=IngestResult, status_code=202)
async def otlp_ingest(request: Request, ctx: Ingest, db: DbSession) -> IngestResult:
    ctype = request.headers.get("content-type", "").split(";")[0].strip().lower()
    is_proto = ctype in ("application/x-protobuf", "application/protobuf")
    if not is_proto and "json" not in ctype:
        raise ValidationAppError(
            "Content-Type must be application/json or application/x-protobuf (OTLP/HTTP)", code="unsupported_media_type"
        )
    from app.core.config import get_settings

    body = _decompress(await request.body(), request.headers.get("content-encoding", ""), get_settings().max_request_body_bytes)
    if is_proto:
        payload = otlp_protobuf_to_dict(body)
    else:
        import json

        try:
            payload = json.loads(body)
        except ValueError as exc:
            raise ValidationAppError("Malformed JSON body") from exc
        if not isinstance(payload, dict):
            raise ValidationAppError("OTLP JSON body must be an object")
    traces = otlp_to_traces(payload)
    _check_batch(len(traces))
    persisted, stats = await TraceIngestionService(db, ctx.project, source="otel").ingest(traces)
    return IngestResult(accepted_traces=stats.traces, accepted_spans=stats.spans, trace_ids=[t.trace_identifier for t in persisted], redactions=stats.redactions)
