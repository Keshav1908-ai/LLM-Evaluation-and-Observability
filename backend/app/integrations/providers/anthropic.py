"""Anthropic Messages API adapter."""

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

API_VERSION = "2023-06-01"
DEFAULT_MAX_TOKENS = 1024


class AnthropicAdapter(ProviderAdapter):
    name = "anthropic"

    @property
    def base_url(self) -> str:
        return (self.config.base_url or "https://api.anthropic.com").rstrip("/")

    def _headers(self) -> dict[str, str]:
        return {
            "x-api-key": self.config.api_key or "",
            "anthropic-version": API_VERSION,
            "content-type": "application/json",
        }

    def _payload(self, request: GenerationRequest, stream: bool = False) -> dict[str, Any]:
        system = "\n\n".join(m.content for m in request.messages if m.role == "system")
        payload: dict[str, Any] = {
            "model": request.model,
            "max_tokens": request.max_tokens or DEFAULT_MAX_TOKENS,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages if m.role != "system"],
        }
        if system:
            payload["system"] = system
        if request.temperature is not None:
            payload["temperature"] = request.temperature
        if request.top_p is not None:
            payload["top_p"] = request.top_p
        if request.stop:
            payload["stop_sequences"] = request.stop
        if stream:
            payload["stream"] = True
        payload.update(request.extra)
        return payload

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        start = time.perf_counter()
        data = await self._post_json(f"{self.base_url}/v1/messages", self._payload(request), self._headers())
        text = "".join(block.get("text", "") for block in data.get("content", []) if block.get("type") == "text")
        usage = data.get("usage") or {}
        return GenerationResult(
            text=text,
            model=data.get("model", request.model),
            provider=self.name,
            usage=Usage(usage.get("input_tokens"), usage.get("output_tokens")),
            latency_ms=ms_since(start),
            finish_reason=data.get("stop_reason"),
            raw={"id": data.get("id")},
        )

    async def generate_stream(self, request: GenerationRequest) -> AsyncIterator[StreamChunk]:
        input_tokens: int | None = None
        try:
            async with self._client() as client:
                async with client.stream(
                    "POST", f"{self.base_url}/v1/messages", json=self._payload(request, True), headers=self._headers()
                ) as resp:
                    if resp.status_code >= 400:
                        await resp.aread()
                        raise classify_http_error(self.name, resp)
                    async for line in resp.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        event = json.loads(line[5:].strip())
                        etype = event.get("type")
                        if etype == "message_start":
                            input_tokens = (event.get("message", {}).get("usage") or {}).get("input_tokens")
                        elif etype == "content_block_delta":
                            yield StreamChunk(delta=(event.get("delta") or {}).get("text", ""))
                        elif etype == "message_delta":
                            out = (event.get("usage") or {}).get("output_tokens")
                            yield StreamChunk(
                                delta="",
                                usage=Usage(input_tokens, out),
                                finish_reason=(event.get("delta") or {}).get("stop_reason"),
                            )
                        elif etype == "message_stop":
                            yield StreamChunk(delta="", done=True)
                            return
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError("Stream timed out", provider=self.name) from exc
        except httpx.TransportError as exc:
            raise ProviderUnavailableError(f"Connection failed: {exc.__class__.__name__}", provider=self.name) from exc

    async def list_models(self) -> list[ModelInfo]:
        data = await self._get_json(f"{self.base_url}/v1/models", self._headers())
        return [ModelInfo(id=m["id"], display_name=m.get("display_name")) for m in data.get("data", [])]
