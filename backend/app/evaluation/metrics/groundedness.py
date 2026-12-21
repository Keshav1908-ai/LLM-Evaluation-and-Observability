"""Relevance and groundedness heuristics based on lexical evidence.

Claims are sentences of the answer. A claim is *supported* when at least `support_threshold` of its content
terms appear in a single reference-context passage (or the union of passages when `allow_union`). This is a
transparent, deterministic approximation of faithfulness; LLM-as-judge can be layered on top.
"""

from __future__ import annotations

from dataclasses import dataclass

from app.evaluation.metrics.text import lexical_similarity, sentences, stemmed_terms


@dataclass
class ClaimSupport:
    claim: str
    support: float
    supported: bool
    best_context_index: int | None


def claim_support(
    answer: str, contexts: list[str], support_threshold: float = 0.6, allow_union: bool = True
) -> list[ClaimSupport]:
    ctx_terms = [set(stemmed_terms(c)) for c in contexts]
    union = set().union(*ctx_terms) if ctx_terms else set()
    results: list[ClaimSupport] = []
    for claim in sentences(answer) or ([answer] if answer.strip() else []):
        terms = set(stemmed_terms(claim))
        if not terms:
            continue
        best, best_idx = 0.0, None
        for i, ct in enumerate(ctx_terms):
            score = len(terms & ct) / len(terms)
            if score > best:
                best, best_idx = score, i
        if allow_union and union:
            best = max(best, len(terms & union) / len(terms) * 0.95)  # small penalty for stitched support
        results.append(ClaimSupport(claim, round(best, 4), best >= support_threshold, best_idx))
    return results


def faithfulness(answer: str, contexts: list[str], support_threshold: float = 0.6) -> tuple[float, list[ClaimSupport]]:
    claims = claim_support(answer, contexts, support_threshold)
    if not claims:
        return 0.0, claims
    return sum(1 for c in claims if c.supported) / len(claims), claims


def answer_relevance(question: str, answer: str) -> tuple[float, dict[str, float]]:
    """Blend of question-term coverage and lexical similarity, scaled so a direct answer scores ~1."""
    q_terms = set(stemmed_terms(question))
    a_terms = set(stemmed_terms(answer))
    if not answer.strip():
        return 0.0, {"coverage": 0.0, "similarity": 0.0}
    cov = len(q_terms & a_terms) / len(q_terms) if q_terms else 1.0
    sim = lexical_similarity(question, answer)
    score = min(1.0, 0.7 * cov + 0.3 * min(1.0, sim * 2))
    return round(score, 6), {"coverage": round(cov, 4), "similarity": round(sim, 4)}


def context_relevance(question: str, contexts: list[str]) -> tuple[float, list[float]]:
    """Mean per-passage share of question terms found in the passage (how on-topic retrieval was)."""
    q_terms = set(stemmed_terms(question))
    if not contexts:
        return 0.0, []
    if not q_terms:
        return 1.0, [1.0] * len(contexts)
    per = [round(len(q_terms & set(stemmed_terms(c))) / len(q_terms), 4) for c in contexts]
    return round(sum(per) / len(per), 6), per


def context_utilization(answer: str, contexts: list[str], min_overlap: float = 0.25) -> tuple[float, list[bool]]:
    """Share of context passages whose content noticeably appears in the answer."""
    a_terms = set(stemmed_terms(answer))
    if not contexts:
        return 0.0, []
    used = []
    for c in contexts:
        ct = set(stemmed_terms(c))
        used.append(bool(ct) and len(ct & a_terms) / len(ct) >= min_overlap)
    return sum(used) / len(used), used
