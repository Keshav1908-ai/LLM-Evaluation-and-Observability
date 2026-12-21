"""ASGI middleware (FastAPI, Starlette, any ASGI app): one trace per HTTP request.

    from fastapi import FastAPI
    from llminsight.integrations.fastapi import LLMInsightMiddleware

    app = FastAPI()
    app.add_middleware(LLMInsightMiddleware)

Inside handlers, spans created with ``@observe``, ``llminsight.span`` or the provider integrations nest
under the request span. An incoming W3C ``traceparent`` header continues the caller's trace.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable, MutableMapping
from typing import Any

from llminsight.client import LLMInsight, get_client
from llminsight.context import parse_traceparent, reset_active, set_active

Scope = MutableMapping[str, Any]
Message = MutableMapping[str, Any]
Receive = Callable[[], Awaitable[Message]]
Send = Callable[[Message], Awaitable[None]]
ASGIApp = Callable[[Scope, Receive, Send], Awaitable[None]]


class LLMInsightMiddleware:
    def __init__(
        self,
        app: ASGIApp,
        client: LLMInsight | None = None,
        *,
        exclude_paths: Iterable[str] = ("/health", "/healthz", "/metrics", "/favicon.ico"),
        user_id_header: str | None = None,
        session_id_header: str | None = None,
    ) -> None:
        self.app = app
        self._client = client
        self.exclude_paths = tuple(exclude_paths)
        self.user_id_header = user_id_header.lower().encode() if user_id_header else None
        self.session_id_header = session_id_header.lower().encode() if session_id_header else None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http" or str(scope.get("path", "")).startswith(self.exclude_paths):
            await self.app(scope, receive, send)
            return

        client = self._client or get_client()
        headers = {k.lower(): v for k, v in scope.get("headers") or []}
        remote = parse_traceparent(headers.get(b"traceparent", b"").decode("latin-1"))
        method = scope.get("method", "GET")
        path = scope.get("path", "/")
        span = client.start_span(
            f"{method} {path}",
            type="agent",
            parent=None,
            trace_id=remote[0] if remote else None,
            parent_span_id=remote[1] if remote else None,
            metadata={"http.method": method, "http.target": path},
            request_id=headers.get(b"x-request-id", b"").decode("latin-1") or None,
            user_id=headers.get(self.user_id_header, b"").decode("latin-1") or None if self.user_id_header else None,
            session_id=headers.get(self.session_id_header, b"").decode("latin-1") or None if self.session_id_header else None,
        )
        status = {"code": 500}

        async def send_wrapper(message: Message) -> None:
            if message.get("type") == "http.response.start":
                status["code"] = int(message.get("status", 500))
            await send(message)

        token = set_active(span)
        try:
            await self.app(scope, receive, send_wrapper)
        except BaseException as exc:
            span.record_exception(exc)
            raise
        finally:
            reset_active(token)
            route = scope.get("route")
            template = getattr(route, "path", None)
            if template:
                span.set_name(f"{method} {template}")
                span.set_metadata(**{"http.route": template})
            span.set_metadata(**{"http.status_code": status["code"]})
            if status["code"] >= 500 and span._record.status != "error":
                span.set_error(f"HTTP {status['code']}", type="HTTPError", category="http_5xx")
            span.end()
