"""Helpers shared by provider integrations (duck-typed: provider SDKs are optional dependencies)."""

from __future__ import annotations

from typing import Any

from llminsight.span import Span

# Request parameters worth recording alongside the messages (never credentials or headers).
RECORDED_PARAMS = (
    "temperature",
    "top_p",
    "max_tokens",
    "max_completion_tokens",
    "stop",
    "seed",
    "presence_penalty",
    "frequency_penalty",
    "response_format",
    "tool_choice",
    "top_k",
)


def get(obj: Any, name: str, default: Any = None) -> Any:
    if obj is None:
        return default
    if isinstance(obj, dict):
        return obj.get(name, default)
    return getattr(obj, name, default)


def params_of(kwargs: dict[str, Any]) -> dict[str, Any]:
    return {k: kwargs[k] for k in RECORDED_PARAMS if k in kwargs and kwargs[k] is not None}


class StreamProxy:
    """Wraps a provider stream: forwards every chunk unchanged, observes it, ends the span when done."""

    def __init__(self, stream: Any, span: Span, on_chunk: Any, on_done: Any) -> None:
        self._stream = stream
        self._span = span
        self._on_chunk = on_chunk
        self._on_done = on_done
        self._iter: Any = None
        self._aiter: Any = None
        self._finished = False

    def _finish(self, exc: BaseException | None = None) -> None:
        if self._finished:
            return
        self._finished = True
        try:
            if exc is not None:
                self._span.record_exception(exc)
            self._on_done(self._span)
        finally:
            self._span.end()

    def _observe(self, chunk: Any) -> None:
        try:
            self._on_chunk(self._span, chunk)
        except Exception:  # noqa: BLE001 - observation must never break the stream
            pass

    # sync iteration
    def __iter__(self) -> StreamProxy:
        return self

    def __next__(self) -> Any:
        if self._iter is None:
            self._iter = iter(self._stream)
        try:
            chunk = next(self._iter)
        except StopIteration:
            self._finish()
            raise
        except BaseException as exc:
            self._finish(exc)
            raise
        self._observe(chunk)
        return chunk

    # async iteration
    def __aiter__(self) -> StreamProxy:
        return self

    async def __anext__(self) -> Any:
        if self._aiter is None:
            self._aiter = self._stream.__aiter__()
        try:
            chunk = await self._aiter.__anext__()
        except StopAsyncIteration:
            self._finish()
            raise
        except BaseException as exc:
            self._finish(exc)
            raise
        self._observe(chunk)
        return chunk

    # context managers / close (the provider SDK streams support these)
    def __enter__(self) -> StreamProxy:
        enter = getattr(self._stream, "__enter__", None)
        if enter:
            enter()
        return self

    def __exit__(self, *exc: Any) -> None:
        self._finish(exc[1] if exc and isinstance(exc[1], BaseException) else None)
        exit_ = getattr(self._stream, "__exit__", None)
        if exit_:
            exit_(*exc)

    async def __aenter__(self) -> StreamProxy:
        enter = getattr(self._stream, "__aenter__", None)
        if enter:
            await enter()
        return self

    async def __aexit__(self, *exc: Any) -> None:
        self._finish(exc[1] if exc and isinstance(exc[1], BaseException) else None)
        exit_ = getattr(self._stream, "__aexit__", None)
        if exit_:
            await exit_(*exc)

    def close(self) -> None:
        self._finish()
        close = getattr(self._stream, "close", None)
        if close:
            close()

    def __getattr__(self, item: str) -> Any:
        return getattr(self._stream, item)
