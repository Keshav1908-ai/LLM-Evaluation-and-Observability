"""LangChain / LangGraph callback handler.

    from llminsight.integrations.langchain import LLMInsightCallbackHandler

    handler = LLMInsightCallbackHandler()
    chain.invoke({"question": "..."}, config={"callbacks": [handler]})

Chains become ``agent`` spans, chat models / LLMs ``llm`` spans (with model, token usage, TTFT when
streaming), tools ``tool`` spans and retrievers ``retrieval`` spans. Nesting follows LangChain's
``run_id``/``parent_run_id``; a top-level run nests under the active LLMInsight span if there is one.
"""

from __future__ import annotations

import threading
from typing import Any
from uuid import UUID

from llminsight.client import LLMInsight, get_client
from llminsight.context import current_span
from llminsight.integrations._common import get
from llminsight.span import Span

try:  # LangChain is optional; subclass its base handler when available so callback managers accept it.
    from langchain_core.callbacks import BaseCallbackHandler as _Base
except ImportError:  # pragma: no cover - exercised only without langchain installed
    _Base = object  # type: ignore[assignment,misc]


def _name(serialized: dict[str, Any] | None, kwargs: dict[str, Any], default: str) -> str:
    if kwargs.get("name"):
        return str(kwargs["name"])
    if serialized:
        if serialized.get("name"):
            return str(serialized["name"])
        ident = serialized.get("id")
        if isinstance(ident, list) and ident:
            return str(ident[-1])
    return default


def _message_dict(message: Any) -> dict[str, Any]:
    role = get(message, "type") or get(message, "role") or "message"
    return {"role": {"human": "user", "ai": "assistant"}.get(role, role), "content": get(message, "content")}


class LLMInsightCallbackHandler(_Base):  # type: ignore[misc,valid-type]
    raise_error = False  # LangChain: never propagate handler errors into the chain
    run_inline = True

    def __init__(self, client: LLMInsight | None = None, *, trace_name: str | None = None, **trace_fields: Any) -> None:
        super().__init__()
        self._client = client
        self._trace_name = trace_name
        self._trace_fields = trace_fields
        self._runs: dict[UUID, Span] = {}
        self._lock = threading.Lock()

    @property
    def client(self) -> LLMInsight:
        return self._client or get_client()

    # ── bookkeeping ─────────────────────────────────────────────────────────
    def _start(self, run_id: UUID, parent_run_id: UUID | None, name: str, type: str, **fields: Any) -> None:
        try:
            with self._lock:
                parent = self._runs.get(parent_run_id) if parent_run_id else None
            if parent is None:
                parent = current_span()
            if parent is None:
                span = self.client.start_span(name, type=type, parent=None, **self._trace_fields, **fields)
                if self._trace_name:
                    span.update_trace(name=self._trace_name)
            else:
                span = self.client.start_span(name, type=type, parent=parent, **fields)
            with self._lock:
                self._runs[run_id] = span
        except Exception:  # noqa: BLE001
            self.client._log_internal_error("langchain.start")

    def _pop(self, run_id: UUID) -> Span | None:
        with self._lock:
            return self._runs.pop(run_id, None)

    def _end(self, run_id: UUID, output: Any = None, error: BaseException | None = None) -> None:
        span = self._pop(run_id)
        if span is None:
            return
        if error is not None:
            span.record_exception(error)
        span.end(output=output)

    # ── chains ──────────────────────────────────────────────────────────────
    def on_chain_start(self, serialized: dict[str, Any] | None, inputs: Any, *, run_id: UUID, parent_run_id: UUID | None = None, tags: list[str] | None = None, metadata: dict[str, Any] | None = None, **kwargs: Any) -> None:
        self._start(run_id, parent_run_id, _name(serialized, kwargs, "chain"), "agent", input=inputs, metadata={"tags": tags or [], **(metadata or {})})

    def on_chain_end(self, outputs: Any, *, run_id: UUID, **kwargs: Any) -> None:
        self._end(run_id, outputs)

    def on_chain_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self._end(run_id, error=error)

    # ── models ──────────────────────────────────────────────────────────────
    def _model_fields(self, serialized: dict[str, Any] | None, kwargs: dict[str, Any]) -> dict[str, Any]:
        params = kwargs.get("invocation_params") or {}
        meta = kwargs.get("metadata") or {}
        model = meta.get("ls_model_name") or params.get("model") or params.get("model_name")
        provider = meta.get("ls_provider") or params.get("_type")
        return {"model": model, "provider": provider, "metadata": {k: params[k] for k in ("temperature", "max_tokens") if k in params}}

    def on_chat_model_start(self, serialized: dict[str, Any] | None, messages: list[list[Any]], *, run_id: UUID, parent_run_id: UUID | None = None, **kwargs: Any) -> None:
        flat = [_message_dict(m) for batch in messages for m in batch]
        self._start(run_id, parent_run_id, _name(serialized, kwargs, "chat_model"), "llm", input={"messages": flat}, **self._model_fields(serialized, kwargs))

    def on_llm_start(self, serialized: dict[str, Any] | None, prompts: list[str], *, run_id: UUID, parent_run_id: UUID | None = None, **kwargs: Any) -> None:
        self._start(run_id, parent_run_id, _name(serialized, kwargs, "llm"), "llm", input={"prompts": prompts}, **self._model_fields(serialized, kwargs))

    def on_llm_new_token(self, token: str, *, run_id: UUID, **kwargs: Any) -> None:
        with self._lock:
            span = self._runs.get(run_id)
        if span is not None and token:
            span.record_first_token()

    def on_llm_end(self, response: Any, *, run_id: UUID, **kwargs: Any) -> None:
        span = self._pop(run_id)
        if span is None:
            return
        try:
            generations = get(response, "generations") or []
            first = generations[0][0] if generations and generations[0] else None
            message = get(first, "message")
            text = get(first, "text") or get(message, "content")
            usage = get(message, "usage_metadata")
            llm_output = get(response, "llm_output") or {}
            token_usage = get(llm_output, "token_usage") or get(llm_output, "usage") or {}
            if usage:
                span.set_usage(get(usage, "input_tokens"), get(usage, "output_tokens"))
            elif token_usage:
                span.set_usage(
                    get(token_usage, "prompt_tokens") or get(token_usage, "input_tokens"),
                    get(token_usage, "completion_tokens") or get(token_usage, "output_tokens"),
                )
            model = get(llm_output, "model_name") or get(get(message, "response_metadata"), "model_name")
            span.set_model(model)
            span.set_output(text)
        finally:
            span.end()

    def on_llm_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self._end(run_id, error=error)

    # ── tools ───────────────────────────────────────────────────────────────
    def on_tool_start(self, serialized: dict[str, Any] | None, input_str: str, *, run_id: UUID, parent_run_id: UUID | None = None, inputs: Any = None, **kwargs: Any) -> None:
        self._start(run_id, parent_run_id, _name(serialized, kwargs, "tool"), "tool", input=inputs if inputs is not None else input_str)

    def on_tool_end(self, output: Any, *, run_id: UUID, **kwargs: Any) -> None:
        self._end(run_id, get(output, "content", output))

    def on_tool_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self._end(run_id, error=error)

    # ── retrievers ──────────────────────────────────────────────────────────
    def on_retriever_start(self, serialized: dict[str, Any] | None, query: str, *, run_id: UUID, parent_run_id: UUID | None = None, **kwargs: Any) -> None:
        self._start(run_id, parent_run_id, _name(serialized, kwargs, "retriever"), "retrieval", input={"query": query})

    def on_retriever_end(self, documents: Any, *, run_id: UUID, **kwargs: Any) -> None:
        docs = [{"content": get(d, "page_content"), "metadata": get(d, "metadata")} for d in documents or []]
        self._end(run_id, {"documents": docs})

    def on_retriever_error(self, error: BaseException, *, run_id: UUID, **kwargs: Any) -> None:
        self._end(run_id, error=error)
