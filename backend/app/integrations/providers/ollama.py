"""Ollama (local models) adapter using /api/chat."""

from __future__ import annotations

import json
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx

from app.integrations.providers.base import (
    GenerationRequest,
    GenerationResult,
    ModelInfo,
    ProviderAdapter,
    ProviderTimeoutError,
    ProviderUnavailableError,
    StreamChunk,
    Usage,
    classify_http_error,
    ms_since,
)


class OllamaAdapter(ProviderAdapter):
    name = "ollama"

    @property
    def base_url(self) -> str:
        return (self.config.base_url or "http://localhost:11434").rstrip("/")

    def _payload(self, request: GenerationRequest, stream: bool) -> dict[str, Any]:
        options: dict[str, Any] = {}
        if request.temperature is not None:
            options["temperature"] = request.temperature
        if request.max_tokens is not None:
            options["num_predict"] = request.max_tokens
        if request.top_p is not None:
            options["top_p"] = request.top_p
        if request.stop:
            options["stop"] = request.stop
        payload: dict[str, Any] = {
            "model": request.model,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "stream": stream,
            "options": options,
        }
        if request.response_format == "json":
            payload["format"] = "json"
        return payload

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        start = time.perf_counter()
        data = await self._post_json(f"{self.base_url}/api/chat", self._payload(request, False), {})
        return GenerationResult(
            text=(data.get("message") or {}).get("content", ""),
            model=data.get("model", request.model),
            provider=self.name,
            usage=Usage(data.get("prompt_eval_count"), data.get("eval_count")),
            latency_ms=ms_since(start),
            finish_reason=data.get("done_reason"),
            raw={"total_duration_ns": data.get("total_duration"), "load_duration_ns": data.get("load_duration")},
        )

    async def generate_stream(self, request: GenerationRequest) -> AsyncIterator[StreamChunk]:
        try:
            async with self._client() as client:
                async with client.stream("POST", f"{self.base_url}/api/chat", json=self._payload(request, True)) as resp:
                    if resp.status_code >= 400:
                        await resp.aread()
                        raise classify_http_error(self.name, resp)
                    async for line in resp.aiter_lines():
                        if not line.strip():
                            continue
                        event = json.loads(line)
                        if event.get("done"):
                            yield StreamChunk(
                                delta="", done=True, usage=Usage(event.get("prompt_eval_count"), event.get("eval_count")),
                                finish_reason=event.get("done_reason"),
                            )
                            return
                        yield StreamChunk(delta=(event.get("message") or {}).get("content", ""))
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError("Stream timed out", provider=self.name) from exc
        except httpx.TransportError as exc:
            raise ProviderUnavailableError(f"Cannot reach Ollama at {self.base_url}", provider=self.name) from exc

    async def list_models(self) -> list[ModelInfo]:
        data = await self._get_json(f"{self.base_url}/api/tags", {})
        return [
            ModelInfo(id=m["name"], display_name=m.get("name"), capabilities=["chat"]) for m in data.get("models", [])
        ]
