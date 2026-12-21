"""``@observe``: trace a function (sync, async, generator or async generator) as a span."""

from __future__ import annotations

import functools
import inspect
from collections.abc import Callable
from typing import TYPE_CHECKING, Any, TypeVar

from llminsight.context import reset_active, set_active

if TYPE_CHECKING:
    from llminsight.client import LLMInsight
    from llminsight.span import Span

F = TypeVar("F", bound=Callable[..., Any])

MAX_STREAM_ITEMS = 1000


def _bind_input(func: Callable[..., Any], args: tuple[Any, ...], kwargs: dict[str, Any]) -> Any:
    try:
        bound = inspect.signature(func).bind_partial(*args, **kwargs)
        data = dict(bound.arguments)
        for implicit in ("self", "cls"):
            data.pop(implicit, None)
        return data
    except (TypeError, ValueError):
        return {"args": list(args), "kwargs": kwargs}


def _stream_output(items: list[Any]) -> Any:
    if items and all(isinstance(i, str) for i in items):
        return "".join(items)
    return items


def observe(
    func: F | None = None,
    *,
    name: str | None = None,
    type: str = "custom",
    capture_input: bool = True,
    capture_output: bool = True,
    client: LLMInsight | None = None,
    **span_fields: Any,
) -> Any:
    """Decorator that records each call as a span nested under the active span.

    Usage: ``@observe``, ``@observe()``, ``@observe(name="retrieve", type="retrieval")``.
    Exceptions are recorded on the span and re-raised unchanged; the wrapped function's behaviour and
    return value are never altered.
    """

    def decorate(fn: F) -> F:
        span_name = name or getattr(fn, "__qualname__", getattr(fn, "__name__", "function"))

        def start(args: tuple[Any, ...], kwargs: dict[str, Any]) -> Span:
            from llminsight.client import get_client

            c = client or get_client()
            span = c.start_span(span_name, type=type, **span_fields)
            if capture_input and span.is_recording:
                span.set_input(_bind_input(fn, args, kwargs))
            return span

        if inspect.isasyncgenfunction(fn):

            @functools.wraps(fn)
            async def agen_wrapper(*args: Any, **kwargs: Any) -> Any:
                span = start(args, kwargs)
                items: list[Any] = []
                agen = fn(*args, **kwargs)
                try:
                    while True:
                        token = set_active(span)
                        try:
                            item = await agen.__anext__()
                        except StopAsyncIteration:
                            break
                        finally:
                            reset_active(token)
                        if len(items) < MAX_STREAM_ITEMS:
                            items.append(item)
                        yield item
                except BaseException as exc:
                    if not isinstance(exc, GeneratorExit):
                        span.record_exception(exc)
                    raise
                finally:
                    await agen.aclose()
                    span.end(output=_stream_output(items) if capture_output else None)

            return agen_wrapper  # type: ignore[return-value]

        if inspect.isgeneratorfunction(fn):

            @functools.wraps(fn)
            def gen_wrapper(*args: Any, **kwargs: Any) -> Any:
                span = start(args, kwargs)
                items: list[Any] = []
                gen = fn(*args, **kwargs)
                try:
                    while True:
                        token = set_active(span)
                        try:
                            item = next(gen)
                        except StopIteration:
                            break
                        finally:
                            reset_active(token)
                        if len(items) < MAX_STREAM_ITEMS:
                            items.append(item)
                        yield item
                except BaseException as exc:
                    if not isinstance(exc, GeneratorExit):
                        span.record_exception(exc)
                    raise
                finally:
                    gen.close()
                    span.end(output=_stream_output(items) if capture_output else None)

            return gen_wrapper  # type: ignore[return-value]

        if inspect.iscoroutinefunction(fn):

            @functools.wraps(fn)
            async def async_wrapper(*args: Any, **kwargs: Any) -> Any:
                span = start(args, kwargs)
                with span:
                    result = await fn(*args, **kwargs)
                    if capture_output:
                        span.set_output(result)
                    return result

            return async_wrapper  # type: ignore[return-value]

        @functools.wraps(fn)
        def sync_wrapper(*args: Any, **kwargs: Any) -> Any:
            span = start(args, kwargs)
            with span:
                result = fn(*args, **kwargs)
                if capture_output:
                    span.set_output(result)
                return result

        return sync_wrapper  # type: ignore[return-value]

    if func is not None and callable(func):
        return decorate(func)
    return decorate
