from __future__ import annotations

import re
import secrets
import unicodedata
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from typing import Literal

from app.core.errors import ValidationAppError

TimeRange = Literal["1h", "24h", "7d", "30d", "90d"]
_RANGE_DELTAS = {
    "1h": timedelta(hours=1),
    "24h": timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
    "90d": timedelta(days=90),
}


def slugify(value: str, max_length: int = 60) -> str:
    value = unicodedata.normalize("NFKD", value).encode("ascii", "ignore").decode()
    value = re.sub(r"[^a-zA-Z0-9]+", "-", value).strip("-").lower()
    return (value or "item")[:max_length]


def unique_suffix() -> str:
    return secrets.token_hex(3)


def _aware(dt: datetime) -> datetime:
    return dt.replace(tzinfo=UTC) if dt.tzinfo is None else dt.astimezone(UTC)


def resolve_time_window(
    range_: str | None, start: datetime | None, end: datetime | None, default: str = "24h"
) -> tuple[datetime, datetime]:
    """Resolve a preset range or explicit [start, end] into an aware UTC window."""
    now = datetime.now(UTC)
    if start or end:
        e = _aware(end) if end else now
        s = _aware(start) if start else e - timedelta(days=7)
        if s >= e:
            raise ValidationAppError("start must be before end")
        if e - s > timedelta(days=366):
            raise ValidationAppError("Time window may not exceed 366 days")
        return s, e
    delta = _RANGE_DELTAS.get(range_ or default)
    if delta is None:
        raise ValidationAppError(f"Unsupported range '{range_}'. Use one of {list(_RANGE_DELTAS)}")
    return now - delta, now


def pick_granularity(start: datetime, end: datetime) -> str:
    span = end - start
    if span <= timedelta(hours=2):
        return "minute"
    if span <= timedelta(days=2):
        return "hour"
    return "day"


def to_float(value: Decimal | float | int | None) -> float | None:
    return float(value) if value is not None else None
