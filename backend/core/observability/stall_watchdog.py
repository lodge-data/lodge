"""Log every thread's stack when an API process stops serving requests.

An API process can stall in two ways that look identical from the edge (every
request it holds hangs while the host, database and Redis stay healthy):

* its event loop is blocked, so nothing async runs at all, or
* every thread in the sync-handler pool is busy and requests queue for one.

A heartbeat task on the event loop records when the loop last ran and how the
thread pool looks. A daemon thread checks that record every second. Once a
stall passes the threshold it logs one dump of every thread's stack (the loop
thread first), then logs the stall's length when it ends. Stacks carry only
file, line and function, never frame locals (see ``thread_snapshot``).
"""

from __future__ import annotations

import asyncio
import logging
import math
import os
import threading
import time
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass

import anyio.to_thread

from backend.core.observability.thread_snapshot import ThreadSnapshot, snapshot_threads

logger = logging.getLogger(__name__)

STALL_THRESHOLD_SECONDS = 5.0
HEARTBEAT_INTERVAL_SECONDS = 0.5
CHECK_INTERVAL_SECONDS = 1.0
# At most one stack dump per minute, so a process that flaps in and out of a
# stall cannot flood the logs. Every stall still logs its start and end.
DUMP_COOLDOWN_SECONDS = 60.0
DUMP_FRAMES_PER_THREAD = 40
WATCHDOG_THREAD_NAME = "lodge-stall-watchdog"


@dataclass(frozen=True)
class PoolState:
    borrowed: int
    total: int
    waiting: int

    @property
    def saturated(self) -> bool:
        """Every worker thread is busy and at least one request is queued."""
        return self.borrowed >= self.total and self.waiting > 0


class StallWatchdog:
    """Detects event-loop and thread-pool stalls from heartbeat records.

    ``record_heartbeat`` runs on the event loop; ``check`` runs on the watchdog
    thread. Both take ``now`` from the same monotonic clock.
    """

    def __init__(
        self,
        *,
        now: float,
        threshold_seconds: float = STALL_THRESHOLD_SECONDS,
        dump_cooldown_seconds: float = DUMP_COOLDOWN_SECONDS,
        snapshot: Callable[[], list[ThreadSnapshot]] = lambda: snapshot_threads(
            max_frames=DUMP_FRAMES_PER_THREAD
        ),
    ) -> None:
        self._threshold = threshold_seconds
        self._cooldown = dump_cooldown_seconds
        self._snapshot = snapshot
        self._lock = threading.Lock()
        self._last_beat = now
        self._loop_thread_id: int | None = None
        self._pool = PoolState(borrowed=0, total=1, waiting=0)
        self._pool_saturated_since: float | None = None
        self._loop_stall_from: float | None = None
        self._pool_stall_from: float | None = None
        self._last_dump_at = -math.inf

    def record_heartbeat(self, now: float, *, loop_thread_id: int, pool: PoolState) -> None:
        with self._lock:
            self._last_beat = now
            self._loop_thread_id = loop_thread_id
            self._pool = pool
            if not pool.saturated:
                self._pool_saturated_since = None
            elif self._pool_saturated_since is None:
                self._pool_saturated_since = now

    def check(self, now: float) -> None:
        with self._lock:
            last_beat = self._last_beat
            loop_thread_id = self._loop_thread_id
            pool = self._pool
            saturated_since = self._pool_saturated_since
        self._check_loop(now, last_beat, loop_thread_id)
        # Pool figures only refresh while the loop runs, so judge the pool
        # only when the loop is healthy.
        if self._loop_stall_from is None:
            self._check_pool(now, pool, saturated_since, loop_thread_id)

    def _check_loop(self, now: float, last_beat: float, loop_thread_id: int | None) -> None:
        lag = now - last_beat
        if lag >= self._threshold:
            if self._loop_stall_from is None:
                self._loop_stall_from = last_beat
                self._report(now, f"API event loop has not run for {lag:.1f}s", loop_thread_id)
            return
        if self._loop_stall_from is not None:
            logger.warning(
                "API event loop resumed after a %.1fs stall", last_beat - self._loop_stall_from
            )
            self._loop_stall_from = None

    def _check_pool(
        self,
        now: float,
        pool: PoolState,
        saturated_since: float | None,
        loop_thread_id: int | None,
    ) -> None:
        if saturated_since is not None and now - saturated_since >= self._threshold:
            if self._pool_stall_from is None:
                self._pool_stall_from = saturated_since
                self._report(
                    now,
                    f"API thread pool exhausted for {now - saturated_since:.1f}s "
                    f"({pool.borrowed}/{pool.total} threads busy, {pool.waiting} waiting)",
                    loop_thread_id,
                )
            return
        if self._pool_stall_from is not None and saturated_since is None:
            logger.warning(
                "API thread pool recovered after %.1fs exhausted", now - self._pool_stall_from
            )
            self._pool_stall_from = None

    def _report(self, now: float, headline: str, loop_thread_id: int | None) -> None:
        # Each API container runs several uvicorn worker processes.
        headline = f"{headline} (pid {os.getpid()})"
        if now - self._last_dump_at < self._cooldown:
            logger.warning(
                "%s; stack dump skipped, the last one was %.0fs ago",
                headline,
                now - self._last_dump_at,
            )
            return
        self._last_dump_at = now
        stacks = _format(self._snapshot(), loop_thread_id)
        logger.warning("%s; thread stacks:\n%s", headline, stacks)


def _short_path(filename: str) -> str:
    for marker in ("/site-packages/", "/app/"):
        if marker in filename:
            return filename.split(marker, 1)[1]
    return filename


def _format(snapshots: list[ThreadSnapshot], loop_thread_id: int | None) -> str:
    ordered = sorted(
        (s for s in snapshots if s.name != WATCHDOG_THREAD_NAME),
        key=lambda s: (s.id != loop_thread_id, s.id),
    )
    lines: list[str] = []
    for snapshot in ordered:
        role = " [event loop]" if snapshot.id == loop_thread_id else ""
        lines.append(f"--- {snapshot.name} ({snapshot.id}){role}")
        lines.extend(
            f"    {_short_path(frame.filename)}:{frame.lineno} in {frame.function}"
            for frame in snapshot.frames
        )
        if snapshot.truncated:
            lines.append("    ... deeper frames omitted")
    return "\n".join(lines)


async def _heartbeat(watchdog: StallWatchdog, interval_seconds: float) -> None:
    loop_thread_id = threading.get_ident()
    limiter = anyio.to_thread.current_default_thread_limiter()
    while True:
        stats = limiter.statistics()
        watchdog.record_heartbeat(
            time.monotonic(),
            loop_thread_id=loop_thread_id,
            pool=PoolState(
                borrowed=stats.borrowed_tokens,
                total=int(stats.total_tokens),
                waiting=stats.tasks_waiting,
            ),
        )
        await asyncio.sleep(interval_seconds)


def _watch(watchdog: StallWatchdog, stop: threading.Event, interval_seconds: float) -> None:
    while not stop.wait(interval_seconds):
        try:
            watchdog.check(time.monotonic())
        except Exception:
            # A failed check must not end the watch: log it and keep going.
            logger.exception("API stall watchdog check failed")


@asynccontextmanager
async def running_stall_watchdog(
    *,
    heartbeat_interval_seconds: float = HEARTBEAT_INTERVAL_SECONDS,
    check_interval_seconds: float = CHECK_INTERVAL_SECONDS,
    watchdog: StallWatchdog | None = None,
) -> AsyncIterator[StallWatchdog]:
    """Run the heartbeat and the watchdog thread for the enclosed lifetime."""
    active = watchdog or StallWatchdog(now=time.monotonic())
    stop = threading.Event()
    heartbeat = asyncio.create_task(_heartbeat(active, heartbeat_interval_seconds))
    thread = threading.Thread(
        target=_watch,
        args=(active, stop, check_interval_seconds),
        name=WATCHDOG_THREAD_NAME,
        daemon=True,
    )
    thread.start()
    try:
        yield active
    finally:
        stop.set()
        heartbeat.cancel()
        with suppress(asyncio.CancelledError):
            await heartbeat
        thread.join(timeout=check_interval_seconds + 1)
