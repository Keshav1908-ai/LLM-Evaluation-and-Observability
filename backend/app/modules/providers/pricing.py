"""Versioned pricing lookup and cost estimation.

Estimated cost = input_tokens * input_price / 1e6 + output_tokens * output_price / 1e6

Lookup precedence for (provider, model, at):
  1. project-specific row with effective_at <= at (latest wins)
  2. global row (project_id NULL) with effective_at <= at (latest wins)
Costs are always *estimates* and are never presented as provider billing.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal

from sqlalchemy import or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models import ModelPricing

MILLION = Decimal(1_000_000)
COST_QUANT = Decimal("0.00000001")


@dataclass(frozen=True)
class PriceQuote:
    pricing_id: uuid.UUID
    input_per_million: Decimal
    output_per_million: Decimal
    currency: str
    version: int


def estimate_cost(input_tokens: int | None, output_tokens: int | None, quote: PriceQuote | None) -> Decimal | None:
    if quote is None or (input_tokens is None and output_tokens is None):
        return None
    cost = (Decimal(input_tokens or 0) * quote.input_per_million + Decimal(output_tokens or 0) * quote.output_per_million) / MILLION
    return cost.quantize(COST_QUANT, rounding=ROUND_HALF_UP)


class PricingResolver:
    """Loads all candidate price rows for a project once, then resolves quotes in memory (per ingestion batch)."""

    def __init__(self, rows: list[ModelPricing]) -> None:
        self._rows: dict[str, list[ModelPricing]] = {}
        for row in rows:
            self._rows.setdefault(row.model_identifier.lower(), []).append(row)
        for lst in self._rows.values():
            # project rows first, then most recent effective_at
            lst.sort(key=lambda r: (r.project_id is None, -r.effective_at.timestamp()))

    @classmethod
    async def load(cls, db: AsyncSession, project_id: uuid.UUID) -> PricingResolver:
        rows = (
            await db.scalars(
                select(ModelPricing).where(
                    or_(ModelPricing.project_id == project_id, ModelPricing.project_id.is_(None)),
                    ModelPricing.is_active.is_(True),
                )
            )
        ).all()
        return cls(list(rows))

    def quote(self, model: str | None, at: datetime, provider: str | None = None) -> PriceQuote | None:
        if not model:
            return None
        candidates = self._rows.get(model.lower())
        if not candidates:
            return None
        for scope_project in (True, False):
            for row in candidates:
                if (row.project_id is not None) != scope_project:
                    continue
                if provider and row.provider not in (provider, "any"):
                    continue
                if row.effective_at <= at:
                    return PriceQuote(row.id, Decimal(row.input_price_per_million), Decimal(row.output_price_per_million), row.currency, row.version)
        return None


# Illustrative defaults so cost analytics work out of the box. They are NOT authoritative: verify against the
# provider's pricing page and override in Settings → Pricing (a new version is recorded on every change).
DEFAULT_PRICE_SOURCE = "LLMInsight sample price list — illustrative, verify with provider"
DEFAULT_PRICES: list[tuple[str, str, float, float, int | None]] = [
    # provider, model, input $/1M, output $/1M, context window
    ("openai", "gpt-4o", 2.50, 10.00, 128_000),
    ("openai", "gpt-4o-mini", 0.15, 0.60, 128_000),
    ("openai", "gpt-4.1", 2.00, 8.00, 1_000_000),
    ("openai", "gpt-4.1-mini", 0.40, 1.60, 1_000_000),
    ("anthropic", "claude-sonnet-4-5", 3.00, 15.00, 200_000),
    ("anthropic", "claude-haiku-4-5", 1.00, 5.00, 200_000),
    ("anthropic", "claude-opus-4-1", 15.00, 75.00, 200_000),
    ("gemini", "gemini-2.5-pro", 1.25, 10.00, 1_000_000),
    ("gemini", "gemini-2.5-flash", 0.30, 2.50, 1_000_000),
    ("ollama", "llama3.1:8b", 0.0, 0.0, 128_000),
    ("ollama", "qwen2.5:7b", 0.0, 0.0, 32_000),
    # Mock models are priced so simulated runs exercise cost analytics; clearly labelled simulated.
    ("mock", "mock-large", 3.00, 15.00, 200_000),
    ("mock", "mock-medium", 0.50, 1.50, 128_000),
    ("mock", "mock-small", 0.10, 0.40, 32_000),
]
