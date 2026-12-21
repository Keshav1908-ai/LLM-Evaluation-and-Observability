"""Google Gemini (Generative Language API v1beta) adapter."""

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


class GeminiAdapter(ProviderAdapter):
    name = "gemini"

    @property
    def base_url(self) -> str:
        return (self.config.base_url or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")

    def _headers(self) -> dict[str, str]:
        # Header auth keeps the key out of URLs (and therefore out of access logs).
        return {"x-goog-api-key": self.config.api_key or "", "Content-Type": "application/json"}

    def _payload(self, request: GenerationRequest) -> dict[str, Any]:
        system = "\n\n".join(m.content for m in request.messages if m.role == "system")
        contents = [
            {"role": "model" if m.role == "assistant" else "user", "parts": [{"text": m.content}]}
            for m in request.messages
            if m.role != "system"
        ]
        gen: dict[str, Any] = {}
        if request.temperature is not None:
            gen["temperature"] = request.temperature
        if request.max_tokens is not None:
            gen["maxOutputTokens"] = request.max_tokens
        if request.top_p is not None:
            gen["topP"] = request.top_p
        if request.stop:
            gen["stopSequences"] = request.stop
        if request.response_format == "json":
            gen["responseMimeType"] = "application/json"
        payload: dict[str, Any] = {"contents": contents}
        if gen:
            payload["generationConfig"] = gen
        if system:
            payload["systemInstruction"] = {"parts": [{"text": system}]}
        return payload

    @staticmethod
    def _parse(data: dict[str, Any]) -> tuple[str, Usage, str | None]:
        candidates = data.get("candidates") or [{}]
        parts = (candidates[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts)
        meta = data.get("usageMetadata") or {}
        return text, Usage(meta.get("promptTokenCount"), meta.get("candidatesTokenCount")), candidates[0].get("finishReason")

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        start = time.perf_counter()
        data = await self._post_json(
            f"{self.base_url}/models/{request.model}:generateContent", self._payload(request), self._headers()
        )
        text, usage, finish = self._parse(data)
        return GenerationResult(
            text=text, model=request.model, provider=self.name, usage=usage, latency_ms=ms_since(start),
            finish_reason=finish, raw={"modelVersion": data.get("modelVersion")},
        )

    async def generate_stream(self, request: GenerationRequest) -> AsyncIterator[StreamChunk]:
        url = f"{self.base_url}/models/{request.model}:streamGenerateContent?alt=sse"
        try:
            async with self._client() as client:
                async with client.stream("POST", url, json=self._payload(request), headers=self._headers()) as resp:
                    if resp.status_code >= 400:
                        await resp.aread()
                        raise classify_http_error(self.name, resp)
                    async for line in resp.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        text, usage, finish = self._parse(json.loads(line[5:].strip()))
                        yield StreamChunk(delta=text, usage=usage if usage.total_tokens else None, finish_reason=finish)
            yield StreamChunk(delta="", done=True)
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError("Stream timed out", provider=self.name) from exc
        except httpx.TransportError as exc:
            raise ProviderUnavailableError(f"Connection failed: {exc.__class__.__name__}", provider=self.name) from exc

    async def list_models(self) -> list[ModelInfo]:
        data = await self._get_json(f"{self.base_url}/models", self._headers())
        out = []
        for m in data.get("models", []):
            if "generateContent" not in m.get("supportedGenerationMethods", []):
                continue
            out.append(
                ModelInfo(
                    id=m["name"].removeprefix("models/"),
                    display_name=m.get("displayName"),
                    context_window=m.get("inputTokenLimit"),
                    capabilities=["chat"],
                )
            )
        return out
