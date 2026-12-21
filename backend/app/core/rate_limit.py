"""Sliding-window rate limiting. Redis-backed when available, in-memory otherwise."""

from __future__ import annotations

import logging
import time
from collections import defaultdict, deque

from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse, Response

from app.core.config import get_settings

logger = logging.getLogger("llminsight.ratelimit")


class InMemoryLimiter:
    def __init__(self) -> None:
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    async def hit(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        now = time.monotonic()
        q = self._hits[key]
        while q and q[0] <= now - window_seconds:
            q.popleft()
        if len(q) >= limit:
            retry_after = int(q[0] + window_seconds - now) + 1
            return False, retry_after
        q.append(now)
        return True, 0

    def reset(self) -> None:
        self._hits.clear()


class RedisLimiter:
    def __init__(self, redis) -> None:  # type: ignore[no-untyped-def]
        self._redis = redis

    async def hit(self, key: str, limit: int, window_seconds: int) -> tuple[bool, int]:
        bucket = int(time.time() // window_seconds)
        rkey = f"rl:{key}:{bucket}"
        count = await self._redis.incr(rkey)
        if count == 1:
            await self._redis.expire(rkey, window_seconds + 1)
        if count > limit:
            return False, window_seconds - int(time.time() % window_seconds)
        return True, 0

    def reset(self) -> None:  # pragma: no cover
        pass


limiter: InMemoryLimiter | RedisLimiter = InMemoryLimiter()


def set_limiter(new: InMemoryLimiter | RedisLimiter) -> None:
    global limiter
    limiter = new


def _classify(path: str, method: str) -> tuple[str, int] | None:
    s = get_settings()
    if path.startswith("/api/v1/auth/") and method == "POST":
        return "auth", s.rate_limit_auth_per_minute
    if path.startswith(("/api/v1/traces", "/api/v1/otel")) and method == "POST":
        return "ingest", s.rate_limit_ingest_per_minute
    if path.startswith("/api/"):
        return "default", s.rate_limit_default_per_minute
    return None


class RateLimitMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        if not get_settings().rate_limit_enabled:
            return await call_next(request)
        cls = _classify(request.url.path, request.method)
        if cls is None:
            return await call_next(request)
        bucket, limit = cls
        ip = request.client.host if request.client else "unknown"
        identity = request.headers.get("authorization", "")[:20] or ip  # API keys get their own bucket
        try:
            allowed, retry_after = await limiter.hit(f"{bucket}:{identity}:{ip}", limit, 60)
        except Exception:  # noqa: BLE001 - never fail requests because the limiter backend is down
            logger.warning("rate limiter backend unavailable; allowing request")
            allowed, retry_after = True, 0
        if not allowed:
            return JSONResponse(
                {
                    "error": {
                        "code": "rate_limited",
                        "message": "Too many requests; slow down.",
                        "details": {"retry_after_seconds": retry_after},
                        "request_id": getattr(request.state, "request_id", None),
                    }
                },
                status_code=429,
                headers={"Retry-After": str(retry_after)},
            )
        return await call_next(request)
