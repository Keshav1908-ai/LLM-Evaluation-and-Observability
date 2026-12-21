"""Provider-agnostic contracts. Core business logic depends only on this module."""

from __future__ import annotations

import abc
import asyncio
import logging
import random
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Literal, TypeVar

import httpx

logger = logging.getLogger("llminsight.providers")

T = TypeVar("T")


# --------------------------------------------------------------------------- data contracts


@dataclass
class ChatMessage:
    role: Literal["system", "user", "assistant"]
    content: str


@dataclass
class GenerationRequest:
    model: str
    messages: list[ChatMessage]
    temperature: float | None = None
    max_tokens: int | None = None
    top_p: float | None = None
    stop: list[str] | None = None
    response_format: Literal["text", "json"] = "text"
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class Usage:
    input_tokens: int | None = None
    output_tokens: int | None = None

    @property
    def total_tokens(self) -> int | None:
        if self.input_tokens is None and self.output_tokens is None:
            return None
        return (self.input_tokens or 0) + (self.output_tokens or 0)


@dataclass
class GenerationResult:
    text: str
    model: str
    provider: str
    usage: Usage
    latency_ms: int
    time_to_first_token_ms: int | None = None
    finish_reason: str | None = None
    simulated: bool = False
    raw: dict[str, Any] = field(default_factory=dict)  # provider-specific metadata, preserved


@dataclass
class StreamChunk:
    delta: str
    done: bool = False
    usage: Usage | None = None
    finish_reason: str | None = None


@dataclass
class ModelInfo:
    id: str
    display_name: str | None = None
    context_window: int | None = None
    capabilities: list[str] = field(default_factory=list)


@dataclass
class HealthResult:
    ok: bool
    latency_ms: int
    message: str
    models_available: int | None = None


@dataclass
class ProviderConfig:
    provider: str
    api_key: str | None = None
    base_url: str | None = None
    default_model: str | None = None
    timeout_seconds: float = 60.0
    max_retries: int = 2
    options: dict[str, Any] = field(default_factory=dict)


# --------------------------------------------------------------------------- errors


class ProviderError(Exception):
    category = "provider_error"
    retryable = False

    def __init__(self, message: str, *, provider: str, status_code: int | None = None, body: Any = None) -> None:
        super().__init__(message)
        self.provider = provider
        self.status_code = status_code
        self.body = body

    def to_dict(self) -> dict[str, Any]:
        return {
            "category": self.category,
            "message": str(self),
            "provider": self.provider,
            "status_code": self.status_code,
            "retryable": self.retryable,
        }


class ProviderAuthError(ProviderError):
    category = "authentication"


class ProviderRateLimitError(ProviderError):
    category = "rate_limit"
    retryable = True


class ProviderTimeoutError(ProviderError):
    category = "timeout"
    retryable = True


class ProviderUnavailableError(ProviderError):
    category = "unavailable"
    retryable = True


class ProviderBadRequestError(ProviderError):
    category = "bad_request"


class ProviderNotFoundError(ProviderError):
    category = "not_found"


def classify_http_error(provider: str, response: httpx.Response) -> ProviderError:
    status = response.status_code
    try:
        body: Any = response.json()
    except ValueError:
        body = response.text[:500]
    message = _extract_message(body) or f"HTTP {status}"
    cls: type[ProviderError]
    if status in (401, 403):
        cls = ProviderAuthError
    elif status == 429:
        cls = ProviderRateLimitError
    elif status == 404:
        cls = ProviderNotFoundError
    elif status in (408, 504):
        cls = ProviderTimeoutError
    elif status >= 500:
        cls = ProviderUnavailableError
    else:
        cls = ProviderBadRequestError
    return cls(message, provider=provider, status_code=status, body=body)


def _extract_message(body: Any) -> str | None:
    if isinstance(body, dict):
        err = body.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err)
        if isinstance(err, str):
            return err
        if "message" in body:
            return str(body["message"])
    if isinstance(body, str) and body:
        return body[:300]
    return None


# --------------------------------------------------------------------------- retry


async def with_retries(
    fn: Callable[[], Awaitable[T]],
    *,
    max_retries: int,
    base_delay: float = 0.5,
    max_delay: float = 8.0,
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
) -> T:
    """Exponential backoff with full jitter on retryable ProviderErrors."""
    attempt = 0
    while True:
        try:
            return await fn()
        except ProviderError as exc:
            if not exc.retryable or attempt >= max_retries:
                raise
            delay = min(max_delay, base_delay * (2**attempt)) * random.uniform(0.5, 1.0)
            logger.info("provider retry", extra={"provider": exc.provider, "attempt": attempt + 1, "category": exc.category})
            attempt += 1
            await sleep(delay)


# --------------------------------------------------------------------------- adapter base


class ProviderAdapter(abc.ABC):
    """Common interface implemented by every provider adapter."""

    name: str = "base"

    def __init__(self, config: ProviderConfig, *, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self.config = config
        self._transport = transport

    def _client(self, **kwargs: Any) -> httpx.AsyncClient:
        return httpx.AsyncClient(
            timeout=httpx.Timeout(self.config.timeout_seconds, connect=min(10.0, self.config.timeout_seconds)),
            transport=self._transport,
            **kwargs,
        )

    async def _post_json(self, url: str, payload: dict[str, Any], headers: dict[str, str]) -> dict[str, Any]:
        async def _once() -> dict[str, Any]:
            try:
                async with self._client() as client:
                    resp = await client.post(url, json=payload, headers=headers)
            except httpx.TimeoutException as exc:
                raise ProviderTimeoutError(f"Request timed out after {self.config.timeout_seconds}s", provider=self.name) from exc
            except httpx.TransportError as exc:
                raise ProviderUnavailableError(f"Connection failed: {exc.__class__.__name__}", provider=self.name) from exc
            if resp.status_code >= 400:
                raise classify_http_error(self.name, resp)
            try:
                return resp.json()
            except ValueError as exc:
                raise ProviderUnavailableError("Provider returned invalid JSON", provider=self.name) from exc

        return await with_retries(_once, max_retries=self.config.max_retries)

    async def _get_json(self, url: str, headers: dict[str, str]) -> dict[str, Any]:
        try:
            async with self._client() as client:
                resp = await client.get(url, headers=headers)
        except httpx.TimeoutException as exc:
            raise ProviderTimeoutError("Request timed out", provider=self.name) from exc
        except httpx.TransportError as exc:
            raise ProviderUnavailableError(f"Connection failed: {exc.__class__.__name__}", provider=self.name) from exc
        if resp.status_code >= 400:
            raise classify_http_error(self.name, resp)
        return resp.json()

    @abc.abstractmethod
    async def generate(self, request: GenerationRequest) -> GenerationResult: ...

    @abc.abstractmethod
    def generate_stream(self, request: GenerationRequest) -> AsyncIterator[StreamChunk]: ...

    @abc.abstractmethod
    async def list_models(self) -> list[ModelInfo]: ...

    async def health_check(self) -> HealthResult:
        start = time.perf_counter()
        try:
            models = await self.list_models()
        except ProviderError as exc:
            return HealthResult(ok=False, latency_ms=_ms(start), message=f"{exc.category}: {exc}")
        return HealthResult(ok=True, latency_ms=_ms(start), message="Connected", models_available=len(models))

    async def generate_via_stream(self, request: GenerationRequest) -> GenerationResult:
        """Run a streaming generation and assemble a GenerationResult, measuring time to first token."""
        start = time.perf_counter()
        ttft: int | None = None
        parts: list[str] = []
        usage = Usage()
        finish: str | None = None
        async for chunk in self.generate_stream(request):
            if chunk.delta and ttft is None:
                ttft = _ms(start)
            parts.append(chunk.delta)
            if chunk.usage:
                usage = chunk.usage
            if chunk.finish_reason:
                finish = chunk.finish_reason
        return GenerationResult(
            text="".join(parts),
            model=request.model,
            provider=self.name,
            usage=usage,
            latency_ms=_ms(start),
            time_to_first_token_ms=ttft,
            finish_reason=finish,
        )


def _ms(start: float) -> int:
    return int((time.perf_counter() - start) * 1000)


def ms_since(start: float) -> int:
    return _ms(start)
