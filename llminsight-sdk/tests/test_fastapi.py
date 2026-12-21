from __future__ import annotations

import pytest

pytest.importorskip("starlette")

from starlette.applications import Starlette
from starlette.responses import JSONResponse, PlainTextResponse
from starlette.routing import Route
from starlette.testclient import TestClient

import llminsight
from llminsight.integrations.fastapi import LLMInsightMiddleware


async def ok(request):
    with llminsight.span("inner-work", type="tool"):
        pass
    return JSONResponse({"ok": True})


async def crash(request):
    raise RuntimeError("handler exploded")


async def health(request):
    return PlainTextResponse("ok")


def _app(client) -> Starlette:
    app = Starlette(routes=[Route("/items/{item_id}", ok), Route("/crash", crash), Route("/health", health)])
    app.add_middleware(LLMInsightMiddleware, client=client, user_id_header="x-user-id")
    return app


def test_request_trace_with_route_template_and_nested_span(client, mem):
    with TestClient(_app(client)) as http:
        r = http.get("/items/42", headers={"x-user-id": "u-7", "x-request-id": "req-1"})
    assert r.status_code == 200
    p = mem.payloads[0]
    root = next(s for s in p["spans"] if s["parent_span_id"] is None)
    inner = next(s for s in p["spans"] if s["name"] == "inner-work")
    assert root["name"] == "GET /items/{item_id}"
    assert p["name"] == "GET /items/{item_id}"
    assert root["metadata"]["http.status_code"] == 200 and root["metadata"]["http.route"] == "/items/{item_id}"
    assert inner["parent_span_id"] == root["span_id"]
    assert p["user_id"] == "u-7" and p["request_id"] == "req-1"


def test_traceparent_is_continued(client, mem):
    tp = "00-4bf92f3577b34da6a3ce929d0e0e4736-00f067aa0ba902b7-01"
    with TestClient(_app(client)) as http:
        http.get("/items/1", headers={"traceparent": tp})
    p = mem.payloads[0]
    assert p["trace_id"] == "4bf92f3577b34da6a3ce929d0e0e4736"
    root = next(s for s in p["spans"] if s["name"].startswith("GET"))
    assert root["parent_span_id"] == "00f067aa0ba902b7"


def test_exceptions_mark_trace_error_and_excluded_paths(client, mem):
    with TestClient(_app(client), raise_server_exceptions=False) as http:
        assert http.get("/crash").status_code == 500
        assert http.get("/health").status_code == 200
    assert len(mem.payloads) == 1  # /health excluded
    root = mem.payloads[0]["spans"][0]
    assert root["status"] == "error" and root["error"]["message"] == "handler exploded"
