"""Ranking metrics for retrieval evaluation. Inputs are ordered retrieved ids and the relevant set/grades."""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence


def precision_at_k(retrieved: Sequence[str], relevant: set[str], k: int) -> float:
    if k <= 0:
        raise ValueError("k must be positive")
    top = list(retrieved)[:k]
    if not top:
        return 0.0
    return sum(1 for d in top if d in relevant) / k


def recall_at_k(retrieved: Sequence[str], relevant: set[str], k: int) -> float:
    if not relevant:
        return 1.0
    top = set(list(retrieved)[:k])
    return len(top & relevant) / len(relevant)


def reciprocal_rank(retrieved: Sequence[str], relevant: set[str]) -> float:
    for i, doc in enumerate(retrieved, start=1):
        if doc in relevant:
            return 1.0 / i
    return 0.0


def mean_reciprocal_rank(queries: Sequence[tuple[Sequence[str], set[str]]]) -> float:
    if not queries:
        return 0.0
    return sum(reciprocal_rank(r, rel) for r, rel in queries) / len(queries)


def dcg_at_k(gains: Sequence[float], k: int) -> float:
    return sum((2**g - 1) / math.log2(i + 2) for i, g in enumerate(list(gains)[:k]))


def ndcg_at_k(retrieved: Sequence[str], grades: Mapping[str, float], k: int) -> float:
    """NDCG@k with exponential gain. `grades` maps doc id -> graded relevance (binary relevance = 1.0)."""
    gains = [float(grades.get(d, 0.0)) for d in list(retrieved)[:k]]
    ideal = sorted((float(g) for g in grades.values() if g > 0), reverse=True)
    idcg = dcg_at_k(ideal, k)
    if idcg == 0:
        return 0.0
    return dcg_at_k(gains, k) / idcg
