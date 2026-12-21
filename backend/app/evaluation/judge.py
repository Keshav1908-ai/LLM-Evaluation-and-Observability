"""LLM-as-a-judge evaluator.

Judge scores are *estimates*. Every judge result records the instructions, the judge model, the raw score,
the reasoning and a timestamp. With the mock provider the judge is a deterministic heuristic (lexical
relevance/faithfulness blend) and the result is explicitly marked simulated.
"""

from __future__ import annotations

import json
import re
from datetime import UTC, datetime
from typing import Any

from app.evaluation.metrics import groundedness
from app.evaluation.metrics.text import lexical_similarity
from app.evaluation.registry import EvalContext, MetricOutcome
from app.integrations.providers.base import ChatMessage, GenerationRequest, ProviderAdapter, ProviderError

DEFAULT_CRITERIA = (
    "Rate the RESPONSE for correctness, relevance to the INPUT and faithfulness to the REFERENCE/CONTEXT "
    "when provided. Penalize unsupported claims."
)

JUDGE_SYSTEM = (
    "You are a strict evaluation judge. Score the response on a 1-5 integer scale using the criteria. "
    'Reply ONLY with JSON: {"score": <1-5>, "reasoning": "<one or two sentences>"}.'
)
JUDGE_VERSION = "1.0.0"


def build_judge_prompt(ctx: EvalContext, criteria: str) -> str:
    parts = [f"CRITERIA:\n{criteria}", f"INPUT:\n{ctx.input_text}", f"RESPONSE:\n{ctx.output}"]
    if ctx.reference:
        parts.append(f"REFERENCE:\n{ctx.reference}")
    if ctx.contexts:
        parts.append("CONTEXT:\n" + "\n---\n".join(ctx.contexts))
    return "\n\n".join(parts)


def parse_judge_response(text: str) -> tuple[int, str]:
    match = re.search(r"\{.*\}", text, re.S)
    if match:
        try:
            data = json.loads(match.group(0))
            score = int(round(float(data["score"])))
            return max(1, min(5, score)), str(data.get("reasoning", ""))[:1000]
        except (ValueError, KeyError, TypeError):
            pass
    digit = re.search(r"\b([1-5])\b", text)
    if digit:
        return int(digit.group(1)), text.strip()[:1000]
    raise ValueError("Judge response did not contain a score")


def simulated_judge(ctx: EvalContext) -> tuple[int, str]:
    relevance, _ = groundedness.answer_relevance(ctx.input_text, ctx.output)
    parts = [relevance]
    if ctx.reference:
        parts.append(min(1.0, lexical_similarity(ctx.output, ctx.reference) * 1.6))
    if ctx.contexts:
        faith, _ = groundedness.faithfulness(ctx.output, ctx.contexts)
        parts.append(faith)
    raw = sum(parts) / len(parts)
    score = 1 + round(raw * 4)
    return score, f"Simulated judge: heuristic blend of relevance/similarity/faithfulness = {raw:.2f}."


async def judge_evaluate(
    ctx: EvalContext, params: dict[str, Any], adapter: ProviderAdapter | None, judge_model: str | None
) -> MetricOutcome:
    criteria = params.get("criteria") or DEFAULT_CRITERIA
    now = datetime.now(UTC).isoformat()
    if adapter is None or judge_model is None:
        return MetricOutcome(None, "No judge model configured", skipped=True)
    simulated = adapter.name == "mock"
    if simulated:
        score, reasoning = simulated_judge(ctx)
        raw_text = None
    else:
        request = GenerationRequest(
            model=judge_model,
            messages=[ChatMessage("system", JUDGE_SYSTEM), ChatMessage("user", build_judge_prompt(ctx, criteria))],
            temperature=0.0,
            max_tokens=300,
        )
        try:
            result = await adapter.generate(request)
            score, reasoning = parse_judge_response(result.text)
            raw_text = result.text
        except ProviderError as exc:
            return MetricOutcome(None, f"Judge call failed: {exc.category}", {"error": exc.to_dict()}, skipped=True)
        except ValueError as exc:
            return MetricOutcome(None, f"Unparseable judge output: {exc}", skipped=True)
    normalized = (score - 1) / 4
    return MetricOutcome(
        round(normalized, 4),
        reasoning,
        {
            "raw_score": score,
            "scale": "1-5",
            "criteria": criteria,
            "judge_model": judge_model,
            "judge_provider": adapter.name,
            "evaluated_at": now,
            "simulated": simulated,
            "is_estimate": True,
            "raw_response": raw_text,
            "judge_version": JUDGE_VERSION,
        },
    )
