"""OpenAI Chat Completions adapter. Also used for OpenAI-compatible endpoints (vLLM, LM Studio, Together…)."""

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


class OpenAIAdapter(ProviderAdapter):
    name = "openai"
    default_base_url = "https://api.openai.com/v1"

    @property
    def base_url(self) -> str:
        return (self.config.base_url or self.default_base_url).rstrip("/")

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"
        org = self.config.options.get("organization")
        if org:
            headers["OpenAI-Organization"] = org
        return headers

    def _payload(self, request: GenerationRequest, stream: bool = False) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": request.model,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
        }
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.max_tokens is not None:
            payload["max_tokens"] = request.max_tokens
        if request.top_p is not None:
            payload["top_p"] = request.top_p
        if request.stop:
            payload["stop"] = request.stop
        if request.response_format == "json":
            payload["response_format"] = {"type": "json_object"}
        if stream:
            payload["stream"] = True
            payload["stream_options"] = {"include_usage": True}
        payload.update(request.extra)
        return payload

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        start = time.perf_counter()
        data = await self._post_json(f"{self.base_url}/chat/completions", self._payload(request), self._headers())
        choice = (data.get("choices") or [{}])[0]
        usage = data.get("usage") or {}
        return GenerationResult(
            text=(choice.get("message") or {}).get("content") or "",
            model=data.get("model", request.model),
            provider=self.name,
            usage=Usage(usage.get("prompt_tokens"), usage.get("completion_tokens")),
            latency_ms=ms_since(start),
            finish_reason=choice.get("finish_reason"),
            raw={"id": data.get("id"), "system_fingerprint": data.get("system_fingerprint")},
        )

    async def generate_stream(self, request: GenerationRequest) -> AsyncIterator[StreamChunk]:
        try:
            async with self._client() as client:
                async with client.stream(
                    "POST", f"{self.base_url}/chat/completions", json=self._payload(request, True), headers=self._headers()
                ) as resp:
                    if resp.status_code >= 400:
                        await resp.aread()
                        raise classify_http_error(self.name, resp)
                    async for line in resp.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        data = line[5:].strip()
                        if data == "[DONE]":
                            yield StreamChunk(delta="", done=True)
                            return
                        event = json.loads(data)
                        usage = event.get("usage")
                        choices = event.get("choices") or []
                        delta = ((choices[0].get("delta") or {}).get("content") or "") if choices else ""
                        finish = choices[0].get("finish_reason") if choices else None
                        yield StreamChunk(
                            delta=delta,
                            usage=Usage(usage.get("prompt_tokens"), usage.get("completion_tokens")) if usage else None,
                            finish_reason=finish,
                        )
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError("Stream timed out", provider=self.name) from exc
        except httpx.TransportError as exc:
            raise ProviderUnavailableError(f"Connection failed: {exc.__class__.__name__}", provider=self.name) from exc

    async def list_models(self) -> list[ModelInfo]:
        data = await self._get_json(f"{self.base_url}/models", self._headers())
        return [ModelInfo(id=m["id"]) for m in data.get("data", []) if "id" in m]


class OpenAICompatibleAdapter(OpenAIAdapter):
    name = "openai_compatible"
    default_base_url = "http://localhost:8001/v1"
