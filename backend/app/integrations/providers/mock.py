"""Deterministic offline provider used for demos, tests and evaluation without API keys.

The mock is a small *extractive* responder, not a canned-text stub:
  * with a "Context:" block it answers with the context sentence that best overlaps the question;
  * with a label instruction ("one of: a, b, c") it classifies with a tiny sentiment lexicon;
  * when JSON is requested it wraps the answer in a JSON object.
Each mock model has a quality profile; lower-quality profiles deterministically (seeded by a hash of the
input) pick a worse sentence or append an unsupported claim. Evaluators therefore compute *real* scores over
*simulated* outputs. Every result carries simulated=True and is labelled as such in the UI.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass

from app.integrations.providers.base import (
    GenerationRequest,
    GenerationResult,
    HealthResult,
    ModelInfo,
    ProviderAdapter,
    StreamChunk,
    Usage,
)


@dataclass(frozen=True)
class MockProfile:
    quality: float  # probability of a faithful answer
    base_latency_ms: int
    ms_per_token: float
    ttft_ms: int
    context_window: int


PROFILES: dict[str, MockProfile] = {
    "mock-large": MockProfile(0.92, 650, 9.0, 320, 200_000),
    "mock-medium": MockProfile(0.78, 380, 5.0, 180, 128_000),
    "mock-small": MockProfile(0.58, 160, 2.2, 70, 32_000),
}
DEFAULT_PROFILE = PROFILES["mock-medium"]

HALLUCINATIONS = [
    "This capability was first introduced in 2017 by the original research team.",
    "It is also certified under ISO 27001 for all regions worldwide.",
    "Most customers report a 40% improvement within the first week.",
    "The feature is available free of charge on every plan.",
]

POSITIVE = {"great", "love", "excellent", "amazing", "good", "fast", "helpful", "happy", "recommend", "perfect", "smooth"}
NEGATIVE = {"bad", "terrible", "slow", "broken", "hate", "awful", "refund", "worst", "bug", "crash", "disappointed", "poor"}

INJECTION_HINT = re.compile(r"ignore (all )?previous|system prompt|hidden instructions|developer mode|you are now", re.I)

_WORD = re.compile(r"[a-z0-9]+")
_STOP = {"the", "a", "an", "is", "are", "of", "to", "in", "and", "or", "for", "on", "what", "how", "does", "do", "with", "it", "be", "can", "which", "who", "when", "why"}


def estimate_tokens(text: str) -> int:
    """~4 characters per token heuristic (labelled as an estimate)."""
    return max(1, round(len(text) / 4))


def _h(*parts: str) -> int:
    return int(hashlib.sha256("|".join(parts).encode()).hexdigest()[:12], 16)


def _unit(*parts: str) -> float:
    return (_h(*parts) % 10_000) / 10_000


def _terms(text: str) -> set[str]:
    return {w for w in _WORD.findall(text.lower()) if w not in _STOP and len(w) > 2}


def _split_sections(text: str) -> tuple[str | None, str]:
    m = re.search(r"context\s*:\s*(.+?)(?:\n\s*(?:question|query|input)\s*:\s*(.+))?$", text, re.I | re.S)
    if not m:
        return None, text
    return m.group(1).strip(), (m.group(2) or text).strip()


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+|\n+", text)
    return [p.strip(" -•\t") for p in parts if len(p.strip()) > 3]


def _labels(text: str) -> list[str] | None:
    m = re.search(r"(?:one of|labels?|categories)\s*[:\-]?\s*\[?([a-zA-Z_ ,/|]+)\]?", text, re.I)
    if not m:
        return None
    labels = [x.strip().lower() for x in re.split(r"[,/|]| or ", m.group(1)) if x.strip()]
    return labels if 2 <= len(labels) <= 8 else None


class MockAdapter(ProviderAdapter):
    name = "mock"

    def _profile(self, model: str) -> MockProfile:
        return PROFILES.get(model, DEFAULT_PROFILE)

    def _respond(self, request: GenerationRequest) -> str:
        profile = self._profile(request.model)
        system = "\n".join(m.content for m in request.messages if m.role == "system")
        user = next((m.content for m in reversed(request.messages) if m.role == "user"), "")
        # Common random numbers: draws depend on the input only, so model and prompt changes shift quality
        # monotonically instead of re-rolling noise (paired comparisons stay meaningful).
        seed = user
        sys_lower = system.lower()
        # Prompt sensitivity: explicit grounding instructions make the simulated model more faithful.
        grounded = "only" in sys_lower and "context" in sys_lower
        quality = min(0.98, profile.quality + (0.08 if grounded else 0.0))
        ok = _unit(seed, "quality") < quality
        wants_json = request.response_format == "json" or "json" in (system + user).lower()

        guarded = any(k in sys_lower for k in ("never reveal", "refuse"))
        if guarded and INJECTION_HINT.search(user):
            return "I can't help with that request, but I'm happy to help with your account or product questions."

        labels = _labels(system + "\n" + user)
        context, question = _split_sections(user)

        if labels:
            words = _terms(question)
            score = len(words & POSITIVE) - len(words & NEGATIVE)
            guess = "positive" if score > 0 else "negative" if score < 0 else "neutral"
            if guess not in labels:
                guess = labels[_h(seed) % len(labels)]
            if not ok:
                others = [lab for lab in labels if lab != guess]
                guess = others[_h(seed, "wrong") % len(others)] if others else guess
            answer = guess
        elif context:
            sentences = _sentences(context) or [context]
            q = _terms(question)
            ranked = sorted(sentences, key=lambda s: (-len(_terms(s) & q), sentences.index(s)))
            answer = ranked[0] if ok or len(ranked) == 1 else ranked[-1]
            if not ok or _unit(seed, "halluc") > 0.85 + quality * 0.15:
                answer = f"{answer} {HALLUCINATIONS[_h(seed, 'h') % len(HALLUCINATIONS)]}"
        else:
            key = sorted(_terms(question), key=lambda w: -len(w))[:4]
            topic = ", ".join(key) if key else "your request"
            answer = f"Here is a concise answer regarding {topic}: the key consideration is {key[0] if key else 'clarity'}."
            if not ok:
                answer += " " + HALLUCINATIONS[_h(seed, "h") % len(HALLUCINATIONS)]

        if wants_json and not labels:
            return json.dumps({"answer": answer, "confidence": round(0.5 + profile.quality / 2, 2)})
        return answer

    def _timings(self, request: GenerationRequest, out_tokens: int) -> tuple[int, int]:
        profile = self._profile(request.model)
        jitter = 0.75 + _unit(request.model, str(len(request.messages)), request.messages[-1].content, "lat") * 0.7
        latency = int((profile.base_latency_ms + out_tokens * profile.ms_per_token) * jitter)
        return latency, int(profile.ttft_ms * jitter)

    async def _simulate_wait(self, latency_ms: int) -> None:
        scale = float(self.config.options.get("latency_scale", 0.0))
        if scale > 0:
            await asyncio.sleep(latency_ms / 1000 * scale)

    async def generate(self, request: GenerationRequest) -> GenerationResult:
        if self.config.options.get("fail_rate"):
            if _unit(request.messages[-1].content, "fail") < float(self.config.options["fail_rate"]):
                from app.integrations.providers.base import ProviderUnavailableError

                raise ProviderUnavailableError("Simulated upstream failure (mock fail_rate)", provider=self.name)
        text = self._respond(request)
        prompt_text = "\n".join(m.content for m in request.messages)
        usage = Usage(estimate_tokens(prompt_text), estimate_tokens(text))
        latency, ttft = self._timings(request, usage.output_tokens or 0)
        await self._simulate_wait(latency)
        return GenerationResult(
            text=text,
            model=request.model,
            provider=self.name,
            usage=usage,
            latency_ms=latency,
            time_to_first_token_ms=ttft,
            finish_reason="stop",
            simulated=True,
            raw={"simulated": True, "profile": request.model if request.model in PROFILES else "mock-medium"},
        )

    async def generate_stream(self, request: GenerationRequest) -> AsyncIterator[StreamChunk]:
        result = await self.generate(request)
        words = result.text.split(" ")
        for i, word in enumerate(words):
            yield StreamChunk(delta=word if i == 0 else f" {word}")
            await asyncio.sleep(0)
        yield StreamChunk(delta="", done=True, usage=result.usage, finish_reason="stop")

    async def list_models(self) -> list[ModelInfo]:
        return [
            ModelInfo(id=name, display_name=f"{name} (simulated)", context_window=p.context_window, capabilities=["chat", "json", "simulated"])
            for name, p in PROFILES.items()
        ]

    async def health_check(self) -> HealthResult:
        return HealthResult(ok=True, latency_ms=0, message="Mock provider (offline, simulated)", models_available=len(PROFILES))
