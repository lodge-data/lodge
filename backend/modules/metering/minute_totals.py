"""Per-minute running totals that a process writes in aggregate, and the loop that writes them.

Request-path usage (admitted requests and sent bytes in ``request_usage``, the
``api_calls`` usage events in ``enterprise/middleware/api_call_metering``) is
counted in memory and written once a second as one row per process, key and
minute. Both writers keep the same books:

* a bucket's total only grows, so the row stores the cumulative total and a write
  retried after an ambiguous failure writes the same number again;
* ``take_dirty`` hands out the buckets that changed since the last write together
  with what is new in them, ``restore`` puts them back after a failed write, and
  nothing is dropped;
* a minute that can no longer change is forgotten once it is written.

``PeriodicFlush`` runs a writer's flush on an interval in a task with an empty
context: a task copies the context of whatever request started it, and a flush
must never run under that request's tenant (row security would scope it).
"""

from __future__ import annotations

import asyncio
import contextvars
import logging
import time
from collections.abc import Awaitable, Callable, Hashable
from datetime import datetime, timedelta, timezone
from typing import Any, Generic, TypeVar, cast

logger = logging.getLogger(__name__)

#: A bucket key; its last element is the minute it counts.
Key = TypeVar("Key", bound=tuple[Hashable, ...])
Totals = tuple[int, ...]

_LOG_EVERY_S = 60.0


def minute(now: datetime | None = None) -> datetime:
    """The start of the UTC minute ``now`` falls in."""
    now = now or datetime.now(timezone.utc)
    return now.replace(second=0, microsecond=0)


def _minute_of(key: tuple[Hashable, ...]) -> datetime:
    return cast(datetime, key[-1])


def _plus(left: Totals, right: Totals) -> Totals:
    return tuple(a + b for a, b in zip(left, right, strict=True))


def _minus(left: Totals, right: Totals) -> Totals:
    return tuple(a - b for a, b in zip(left, right, strict=True))


class MinuteTotals(Generic[Key]):
    """Cumulative totals per bucket, each a fixed-width tuple of counters.

    Not thread-safe: add, take and restore on one event loop thread; a write may
    run in a worker thread with what ``take_dirty`` returned.
    """

    def __init__(self, width: int) -> None:
        self._zero: Totals = (0,) * width
        self._totals: dict[Key, Totals] = {}
        self._flushed: dict[Key, Totals] = {}
        self._dirty: set[Key] = set()
        self._evicted_at: datetime | None = None

    def add(self, key: Key, increments: Totals) -> None:
        self._totals[key] = _plus(self._totals.get(key, self._zero), increments)
        self._dirty.add(key)

    def take_dirty(
        self, order: Callable[[Key], Any] | None = None
    ) -> list[tuple[Key, Totals, Totals]]:
        """Changed buckets as ``(key, cumulative totals, newly taken)``.

        ``order`` sorts them, for a writer whose rows lock shared rows (a stable
        order keeps two processes from deadlocking); unordered otherwise.
        """
        keys = sorted(self._dirty, key=order) if order is not None else list(self._dirty)
        taken = []
        for key in keys:
            total = self._totals[key]
            taken.append((key, total, _minus(total, self._flushed.get(key, self._zero))))
            self._flushed[key] = total
        self._dirty.clear()
        return taken

    def restore(self, taken: list[tuple[Key, Totals, Totals]]) -> None:
        """A write failed: mark the buckets changed again."""
        for key, _total, newly in taken:
            self._flushed[key] = _minus(self._flushed.get(key, self._zero), newly)
            self._dirty.add(key)

    def evict_closed(self, now: datetime | None = None) -> None:
        """Forget minutes that can no longer change and are already written.

        Scans the buckets once per minute: nothing closes in between.
        """
        current = minute(now)
        if current == self._evicted_at:
            return
        self._evicted_at = current
        cutoff = current - timedelta(minutes=2)
        for key in [k for k in self._totals if _minute_of(k) < cutoff and k not in self._dirty]:
            del self._totals[key]
            self._flushed.pop(key, None)


class PeriodicFlush:
    """Run ``flush`` every ``interval()`` seconds on the current event loop."""

    def __init__(self, flush: Callable[[], Awaitable[object]], interval: Callable[[], float]):
        self._flush = flush
        self._interval = interval
        self._task: asyncio.Task[None] | None = None
        self._loop: asyncio.AbstractEventLoop | None = None
        self._last_logged = -_LOG_EVERY_S

    def ensure_running(self) -> None:
        loop = asyncio.get_running_loop()
        if self._task is not None and not self._task.done() and self._loop is loop:
            return
        self._loop = loop
        self._task = loop.create_task(self._run(), context=contextvars.Context())

    async def _run(self) -> None:
        while True:
            await asyncio.sleep(self._interval())
            try:
                await self._flush()
            except asyncio.CancelledError:
                raise
            except Exception:
                now = time.monotonic()
                if now - self._last_logged >= _LOG_EVERY_S:
                    self._last_logged = now
                    logger.warning("Usage flush failed; it will be retried", exc_info=True)

    def stop(self) -> None:
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()


__all__ = ["MinuteTotals", "PeriodicFlush", "minute"]
