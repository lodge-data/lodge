"""Conditional revalidation and server-directed retries for the HTTP client.

Two behaviours every call shares, so a caller does not re-implement them:

* **Revalidation.** A response that carries an ``ETag`` is remembered (the
  ``etag_cache_size`` most recent, least recently used out). The next identical
  request sends ``If-None-Match``; a ``304`` is answered with the remembered
  body without a transfer. Public-app reads and entity pages answer 304
  whenever the data has not changed.
* **Retry-After.** A ``429`` that names a ``Retry-After`` was refused before
  any work ran (a rate limit, a full admission lane), so the identical request
  is retried after that wait, plus jitter, a bounded number of times. A ``503``
  that names one is not always so clean: the server also answers 503 when a
  request ran out of its database budget, after it may have committed part of
  its work. So a 503 is retried only for a request that is safe to repeat
  (:func:`may_retry`). A refusal without the header (an exhausted allowance) is
  not retried: waiting will not clear it. Timeouts are never retried: the
  request may still be running on the server.
"""

from __future__ import annotations

import hashlib
import json
import random
import threading
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Optional

#: Methods whose repeat changes nothing a first attempt did not.
_IDEMPOTENT_METHODS = frozenset({"GET", "HEAD", "PUT"})


def may_retry(status: int, method: str, *, read: bool, deduplicated: bool) -> bool:
    """Whether a refusal with ``status`` may be retried for this request.

    429 always: the server refuses with it only before doing any work. 503 only
    when repeating is safe: an idempotent method, a POST that only reads
    (``read``), or a write sent with an ``Idempotency-Key`` to a route that
    deduplicates by it (``deduplicated``). Any other POST, PATCH or DELETE is
    never repeated, because the server may already have applied it.
    """

    if status == 429:
        return True
    if status != 503:
        return False
    return method.upper() in _IDEMPOTENT_METHODS or read or deduplicated


@dataclass(frozen=True)
class RetryPolicy:
    """How many times, and for how long at most, to wait out a refusal."""

    max_retries: int = 3
    max_delay_seconds: float = 10.0

    def delay(self, retry_after: Optional[str], attempt: int) -> Optional[float]:
        """Seconds to wait before retry ``attempt`` (1-based), or ``None`` to stop."""

        if attempt > self.max_retries or retry_after is None:
            return None
        try:
            base = float(retry_after)
        except ValueError:
            return None
        if base < 0:
            return None
        # Jitter keeps many refused clients from returning in one burst.
        return min(self.max_delay_seconds, base + random.uniform(0, max(base, 0.1) * 0.5))


@dataclass
class CachedResponse:
    etag: str
    status: int
    content: bytes
    headers: dict[str, str]


class ResponseCache:
    """The most recent ETag-validated responses, keyed by request."""

    def __init__(self, capacity: int) -> None:
        self._capacity = capacity
        self._entries: OrderedDict[str, CachedResponse] = OrderedDict()
        self._lock = threading.Lock()

    @property
    def enabled(self) -> bool:
        return self._capacity > 0

    def get(self, key: str) -> Optional[CachedResponse]:
        with self._lock:
            entry = self._entries.get(key)
            if entry is not None:
                self._entries.move_to_end(key)
            return entry

    def put(self, key: str, entry: CachedResponse) -> None:
        if not self.enabled:
            return
        with self._lock:
            self._entries[key] = entry
            self._entries.move_to_end(key)
            while len(self._entries) > self._capacity:
                self._entries.popitem(last=False)


def request_key(
    method: str, path: str, params: dict[str, Any], body: Any, accept: str
) -> Optional[str]:
    """A stable key for a request, or ``None`` when it cannot be revalidated."""

    try:
        canonical = json.dumps(
            [method.upper(), path, sorted(params.items()), body, accept],
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
    except (TypeError, ValueError):
        return None
    # A digest, so a large request body is not kept alive as a cache key.
    return hashlib.sha256(canonical.encode()).hexdigest()


__all__ = [
    "CachedResponse",
    "ResponseCache",
    "RetryPolicy",
    "may_retry",
    "request_key",
]
