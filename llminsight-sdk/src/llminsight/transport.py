"""Non-blocking delivery of trace payloads.

Design goals (the SDK must never slow down or break the instrumented application):
  * ``enqueue`` is O(1), takes a short lock and never performs I/O;
  * a daemon thread batches payloads (by count or time) and POSTs them to ``/api/v1/traces/batch``;
  * transient failures (network errors, 429, 5xx) are retried with exponential backoff + jitter, honouring
    ``Retry-After``; permanent failures (other 4xx) are dropped and logged without the API key;
  * the in-memory buffer is bounded: when full, the oldest payload is dropped and counted;
  * optionally, batches that still fail after all retries are appended to a local JSONL spool and
    re-sent the next time a transport starts (``spool_dir``).
"""

from __future__ import annotations

import collections
import json
import logging
import os
import random
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import httpx

from llminsight._version import __version__

logger = logging.getLogger("llminsight")

INGEST_PATH = "/api/v1/traces/batch"
SERVER_MAX_BATCH = 500


class Transport(Protocol):
    def enqueue(self, payload: dict[str, Any]) -> None: ...
    def flush(self, timeout: float | None = None) -> bool: ...
    def shutdown(self, timeout: float | None = None) -> None: ...


@dataclass
class TransportStats:
    enqueued: int = 0
    sent_traces: int = 0
    sent_batches: int = 0
    dropped_overflow: int = 0
    dropped_rejected: int = 0
    dropped_failed: int = 0
    retries: int = 0
    spooled: int = 0

    def as_dict(self) -> dict[str, int]:
        return dict(self.__dict__)


class _Permanent(Exception):
    pass


class HttpTransport:
    def __init__(
        self,
        host: str,
        api_key: str,
        *,
        flush_at: int = 50,
        flush_interval: float = 1.0,
        max_queue_size: int = 10_000,
        timeout: float = 10.0,
        max_retries: int = 5,
        max_backoff: float = 30.0,
        http_client: httpx.Client | None = None,
        spool_dir: str | os.PathLike[str] | None = None,
    ) -> None:
        self.url = host.rstrip("/") + INGEST_PATH
        self._headers = {
            "Authorization": f"Bearer {api_key}",
            "User-Agent": f"llminsight-sdk-python/{__version__}",
            "Content-Type": "application/json",
        }
        self.flush_at = max(1, min(flush_at, SERVER_MAX_BATCH))
        self.flush_interval = max(0.05, flush_interval)
        self.max_queue_size = max(1, max_queue_size)
        self.max_retries = max(0, max_retries)
        self.max_backoff = max_backoff
        self._client = http_client or httpx.Client(timeout=timeout)
        self._owns_client = http_client is None
        self._queue: collections.deque[dict[str, Any]] = collections.deque()
        self._cond = threading.Condition()
        self._in_flight = 0
        self._flush_requested = False
        self._closing = False
        self._deadline: float | None = None  # while shutting down, stop retrying after this monotonic time
        self.stats = TransportStats()
        self._spool = Path(spool_dir) / "llminsight-spool.jsonl" if spool_dir else None
        self._load_spool()
        self._thread = threading.Thread(target=self._run, name="llminsight-transport", daemon=True)
        self._thread.start()

    # ── producer side ───────────────────────────────────────────────────────
    def enqueue(self, payload: dict[str, Any]) -> None:
        with self._cond:
            if self._closing:
                self.stats.dropped_failed += 1
                return
            if len(self._queue) >= self.max_queue_size:
                self._queue.popleft()
                self.stats.dropped_overflow += 1
                if self.stats.dropped_overflow in (1, 100, 10_000) or self.stats.dropped_overflow % 100_000 == 0:
                    logger.warning("llminsight: buffer full (%d), dropped %d oldest traces so far", self.max_queue_size, self.stats.dropped_overflow)
            self._queue.append(payload)
            self.stats.enqueued += 1
            if len(self._queue) >= self.flush_at:
                self._cond.notify()

    def flush(self, timeout: float | None = 10.0) -> bool:
        """Block until everything enqueued so far has been delivered (or dropped). Returns False on timeout."""
        end = None if timeout is None else time.monotonic() + timeout
        with self._cond:
            self._flush_requested = True
            self._cond.notify_all()
            while self._queue or self._in_flight:
                remaining = None if end is None else end - time.monotonic()
                if remaining is not None and remaining <= 0:
                    return False
                self._cond.wait(remaining if remaining is not None else 0.5)
            self._flush_requested = False
        return True

    def shutdown(self, timeout: float | None = 10.0) -> None:
        with self._cond:
            if self._closing:
                return
            self._deadline = None if timeout is None else time.monotonic() + timeout
        self.flush(timeout)
        with self._cond:
            self._closing = True
            leftover = list(self._queue)
            self._queue.clear()
            self._cond.notify_all()
        if leftover:
            self._spool_or_drop(leftover)
        self._thread.join(timeout=1.0)
        if self._owns_client:
            self._client.close()

    # ── consumer thread ─────────────────────────────────────────────────────
    def _run(self) -> None:
        while True:
            with self._cond:
                # Wait for a full batch unless the interval elapses, a flush is requested, or we're closing.
                wake_at = time.monotonic() + self.flush_interval
                while not self._closing:
                    if self._queue and (self._flush_requested or len(self._queue) >= self.flush_at):
                        break
                    remaining = wake_at - time.monotonic()
                    if remaining <= 0:
                        if self._queue:
                            break
                        wake_at, remaining = time.monotonic() + self.flush_interval, self.flush_interval
                    self._cond.wait(remaining)
                if self._closing and not self._queue:
                    return
                batch = [self._queue.popleft() for _ in range(min(self.flush_at, len(self._queue)))]
                self._in_flight += len(batch)
            try:
                if batch:
                    self._deliver(batch)
            except Exception:  # noqa: BLE001 - the thread must survive anything
                logger.exception("llminsight: unexpected transport error")
            finally:
                with self._cond:
                    self._in_flight -= len(batch)
                    self._cond.notify_all()

    def _deliver(self, batch: list[dict[str, Any]]) -> None:
        try:
            self._send_with_retries(batch)
            self.stats.sent_traces += len(batch)
            self.stats.sent_batches += 1
        except _Permanent:
            self.stats.dropped_rejected += len(batch)
        except Exception:  # noqa: BLE001
            self._spool_or_drop(batch)

    def _send_with_retries(self, batch: list[dict[str, Any]]) -> None:
        body = json.dumps({"traces": batch}, separators=(",", ":"), default=str).encode()
        attempt = 0
        while True:
            retry_after: float | None = None
            try:
                response = self._client.post(self.url, content=body, headers=self._headers)
                if response.status_code < 300:
                    return
                if response.status_code == 413 and len(batch) > 1:
                    mid = len(batch) // 2
                    self._send_with_retries(batch[:mid])
                    self._send_with_retries(batch[mid:])
                    return
                if response.status_code != 429 and response.status_code < 500:
                    logger.warning("llminsight: ingestion rejected %d traces (HTTP %d): %s", len(batch), response.status_code, _error_message(response))
                    raise _Permanent()
                retry_after = _retry_after(response)
                failure: str = f"HTTP {response.status_code}"
            except httpx.HTTPError as exc:
                failure = type(exc).__name__
            if attempt >= self.max_retries:
                logger.warning("llminsight: giving up on %d traces after %d attempts (%s)", len(batch), attempt + 1, failure)
                raise RuntimeError(failure)
            delay = retry_after if retry_after is not None else min(self.max_backoff, 0.5 * 2**attempt)
            delay *= 0.8 + random.random() * 0.4
            if self._deadline is not None and time.monotonic() + delay > self._deadline:
                raise RuntimeError("shutdown deadline reached")
            attempt += 1
            self.stats.retries += 1
            time.sleep(delay)

    # ── local spool ─────────────────────────────────────────────────────────
    def _spool_or_drop(self, payloads: list[dict[str, Any]]) -> None:
        if self._spool is None:
            self.stats.dropped_failed += len(payloads)
            return
        try:
            self._spool.parent.mkdir(parents=True, exist_ok=True)
            with self._spool.open("a", encoding="utf-8") as fh:
                for p in payloads:
                    fh.write(json.dumps(p, default=str) + "\n")
            self.stats.spooled += len(payloads)
        except OSError:
            logger.warning("llminsight: could not write spool file; dropping %d traces", len(payloads))
            self.stats.dropped_failed += len(payloads)

    def _load_spool(self) -> None:
        if self._spool is None or not self._spool.exists():
            return
        try:
            claimed = self._spool.with_suffix(f".{os.getpid()}.sending")
            self._spool.replace(claimed)  # atomic claim so two processes don't resend the same file
            lines = claimed.read_text(encoding="utf-8").splitlines()
            claimed.unlink()
        except OSError:
            return
        for line in lines[-self.max_queue_size :]:
            try:
                self._queue.append(json.loads(line))
            except ValueError:
                continue
        if lines:
            logger.info("llminsight: re-sending %d spooled traces", min(len(lines), self.max_queue_size))


class MemoryTransport:
    """Collects payloads in memory. Useful in tests (``LLMInsight(transport=MemoryTransport())``)."""

    def __init__(self) -> None:
        self.payloads: list[dict[str, Any]] = []
        self._lock = threading.Lock()

    def enqueue(self, payload: dict[str, Any]) -> None:
        with self._lock:
            self.payloads.append(payload)

    def flush(self, timeout: float | None = None) -> bool:
        return True

    def shutdown(self, timeout: float | None = None) -> None:
        return None

    @property
    def spans(self) -> list[dict[str, Any]]:
        return [s for p in self.payloads for s in p["spans"]]


def _retry_after(response: httpx.Response) -> float | None:
    value = response.headers.get("retry-after")
    if not value:
        return None
    try:
        return max(0.0, min(float(value), 60.0))
    except ValueError:
        return None


def _error_message(response: httpx.Response) -> str:
    try:
        return str(response.json().get("error", {}).get("message", ""))[:300]
    except ValueError:
        return response.text[:300]
