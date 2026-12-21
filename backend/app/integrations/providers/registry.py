"""Provider registry: maps provider keys to adapter classes and static metadata."""

from __future__ import annotations

from dataclasses import dataclass

import httpx

from app.integrations.providers.anthropic import AnthropicAdapter
from app.integrations.providers.base import ProviderAdapter, ProviderConfig
from app.integrations.providers.gemini import GeminiAdapter
from app.integrations.providers.mock import MockAdapter
from app.integrations.providers.ollama import OllamaAdapter
from app.integrations.providers.openai import OpenAIAdapter, OpenAICompatibleAdapter


@dataclass(frozen=True)
class ProviderSpec:
    key: str
    label: str
    adapter: type[ProviderAdapter]
    requires_api_key: bool
    requires_base_url: bool
    default_base_url: str | None
    supports_model_discovery: bool = True
    supports_streaming: bool = True


PROVIDERS: dict[str, ProviderSpec] = {
    "openai": ProviderSpec("openai", "OpenAI", OpenAIAdapter, True, False, "https://api.openai.com/v1"),
    "anthropic": ProviderSpec("anthropic", "Anthropic", AnthropicAdapter, True, False, "https://api.anthropic.com"),
    "gemini": ProviderSpec("gemini", "Google Gemini", GeminiAdapter, True, False, "https://generativelanguage.googleapis.com/v1beta"),
    "ollama": ProviderSpec("ollama", "Ollama", OllamaAdapter, False, False, "http://localhost:11434"),
    "openai_compatible": ProviderSpec("openai_compatible", "OpenAI-compatible", OpenAICompatibleAdapter, False, True, None),
    "mock": ProviderSpec("mock", "Mock (offline)", MockAdapter, False, False, None),
}


def build_adapter(config: ProviderConfig, transport: httpx.AsyncBaseTransport | None = None) -> ProviderAdapter:
    spec = PROVIDERS.get(config.provider)
    if spec is None:
        raise ValueError(f"Unsupported provider '{config.provider}'")
    return spec.adapter(config, transport=transport)
