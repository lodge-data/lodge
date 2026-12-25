"""Pace Main compaction by measured database pressure, under a fixed IOPS ceiling.

``IopsGovernor`` alone paces compaction from an estimate of its own writes. It
cannot see the reads the relabel causes, other traffic, or how loaded the disk
already is, and on production a 30% share still saturated the disk: app
queries queued on ``DataFileRead`` until the app hung.

``CompactionPacer`` keeps the governor as the ceiling and scales under it from
what the database reports. Between batches, at most once per
``sample_seconds``, it reads one row: client backends other than its own that
are active, how many of those wait on I/O (``wait_event_type = 'IO'``), the
server-wide ``blks_read`` counter less compaction's own reads, and the round
trip of that query. The query runs on a side connection, so the work
session's commits are not in the measured round trip.

- Any reading at its limit halves the rate and the batch size. The batch
  floor stays high (``MIN_BATCH_ROWS``): under pressure compaction waits
  longer between batches rather than committing many tiny ones.
- Any reading at ``HEAVY_MULTIPLE`` times its limit drops to the floor and
  pauses, with a backoff that doubles while the pressure lasts.
- A quiet reading grows the rate by half, up to the ceiling.
- No reading (the query failed) holds the current rate.

The ceiling is a share of provisioned IOPS: ``quiet_share`` inside the UTC
quiet-hours window, ``day_share`` outside it. Every decision is kept for the
run's progress: the last reading, the window, the rate, and seconds throttled
per reason.
"""

from __future__ import annotations

import logging
import re
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import TYPE_CHECKING, Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.project_branches.compaction_governor import SLEEP_SLICE_SECONDS, IopsGovernor

if TYPE_CHECKING:
    from backend.config.workers import WorkerSettings

logger = logging.getLogger(__name__)

#: The rate scale runs from ``MIN_FACTOR`` to 1 (the ceiling) and starts low.
MIN_FACTOR = 0.02
INITIAL_FACTOR = 0.25
DECREASE = 0.5
INCREASE = 1.5
#: A reading this many times over a limit pauses compaction instead of slowing it.
HEAVY_MULTIPLE = 3
MIN_BATCH_ROWS = 1_000
PAUSE_SECONDS = 5.0
MAX_PAUSE_SECONDS = 120.0
#: Pauses sleep in slices so a cancel or a lost lease is seen within this.
#: Shared with the governor's own long-wait slicing.
PAUSE_SLICE_SECONDS = SLEEP_SLICE_SECONDS
#: Throttle reasons besides the pressure signals.
CEILING = "ceiling"
NO_READING = "no_reading"

#: Client backends other than this one that are running a statement, and the
#: server-wide heap/index block reads (pg_stat_database is per server; the
#: disk is shared by every database on it).
PRESSURE_SQL = text(
    """
    SELECT count(*) FILTER (WHERE wait_event_type = 'IO') AS io_waiting,
           count(*) AS active,
           (SELECT sum(blks_read) FROM pg_stat_database)::bigint AS blks_read
    FROM pg_stat_activity
    WHERE state = 'active' AND backend_type = 'client backend' AND pid <> pg_backend_pid()
    """
)

_QUIET_HOURS = re.compile(r"(\d{2})-(\d{2})")


@dataclass(frozen=True)
class PressureReading:
    io_waiting: int
    active: int
    #: ``None`` on the first reading: a rate needs two.
    blks_read_per_second: float | None
    probe_ms: float

    def as_json(self) -> dict[str, Any]:
        rate = self.blks_read_per_second
        return {
            "io_waiting": self.io_waiting,
            "active": self.active,
            "blks_read_per_second": None if rate is None else round(rate, 1),
            "probe_ms": round(self.probe_ms, 1),
        }


@dataclass(frozen=True)
class PressureLimits:
    """Readings at these values slow compaction; ``HEAVY_MULTIPLE`` times them pause it."""

    io_waiting: int
    active: int
    blks_read_per_second: float
    probe_ms: float

    def exceeded(self, reading: PressureReading, multiple: float = 1) -> str | None:
        """The first signal at or over ``multiple`` times its limit, else ``None``."""

        signals: list[tuple[str, float | None, float]] = [
            ("io_waiting", reading.io_waiting, self.io_waiting),
            ("active", reading.active, self.active),
            ("blks_read", reading.blks_read_per_second, self.blks_read_per_second),
            ("probe_latency", reading.probe_ms, self.probe_ms),
        ]
        for name, value, limit in signals:
            if value is not None and value >= limit * multiple:
                return name
        return None


def parse_quiet_hours(value: str) -> tuple[int, int] | None:
    """``"05-12"`` is 05:00 to 12:00 UTC; ``"22-06"`` wraps midnight; ``""`` is none."""

    value = value.strip()
    if not value:
        return None
    match = _QUIET_HOURS.fullmatch(value)
    if match is None:
        raise ValueError(f"quiet hours must look like 05-12, not {value!r}")
    start, end = int(match.group(1)), int(match.group(2))
    if start > 23 or end > 24 or start == end:
        raise ValueError(f"quiet hours {value!r} are not a window of UTC hours")
    return start, end


def in_quiet_hours(hour: int, window: tuple[int, int] | None) -> bool:
    if window is None:
        return False
    start, end = window
    return start <= hour < end if start < end else hour >= start or hour < end


@dataclass(frozen=True)
class PacingPolicy:
    provisioned_iops: int
    day_share: float
    quiet_share: float
    quiet_hours: tuple[int, int] | None
    max_batch_rows: int
    limits: PressureLimits
    sample_seconds: float = 2.0

    @classmethod
    def from_settings(cls, settings: WorkerSettings) -> PacingPolicy:
        """The policy the settings describe; the settings hold every default."""

        return cls(
            provisioned_iops=settings.main_compaction_provisioned_iops,
            day_share=settings.main_compaction_iops_share,
            quiet_share=settings.main_compaction_quiet_iops_share,
            quiet_hours=parse_quiet_hours(settings.main_compaction_quiet_hours),
            max_batch_rows=settings.main_compaction_batch_rows,
            limits=PressureLimits(
                io_waiting=settings.main_compaction_pressure_io_waiting,
                active=settings.main_compaction_pressure_active_queries,
                blks_read_per_second=settings.main_compaction_pressure_blks_read_per_second,
                probe_ms=settings.main_compaction_pressure_probe_ms,
            ),
        )


class PressureSampler:
    """Run the pressure query on its own session and derive the block-read rate.

    Only the query is timed: checkout and session setup are not pressure.
    """

    def __init__(
        self,
        sessions: Callable[[], AbstractContextManager[Session]],
        *,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._sessions = sessions
        self._clock = clock
        self._previous: tuple[float, int] | None = None
        self._warned = False

    def __call__(self) -> PressureReading | None:
        try:
            with self._sessions() as session:
                started = self._clock()
                row = session.execute(PRESSURE_SQL).one()
                now = self._clock()
        except Exception:  # noqa: BLE001 - pacing falls back to holding its rate
            if not self._warned:
                logger.warning("main compaction pressure query failed", exc_info=True)
                self._warned = True
            return None
        rate = None
        blks_read = None if row.blks_read is None else int(row.blks_read)
        if blks_read is not None:
            if self._previous is not None and now > self._previous[0]:
                rate = max(blks_read - self._previous[1], 0) / (now - self._previous[0])
            self._previous = (now, blks_read)
        return PressureReading(
            io_waiting=int(row.io_waiting),
            active=int(row.active),
            blks_read_per_second=rate,
            probe_ms=(now - started) * 1000,
        )


class CompactionPacer:
    """Decide each batch's size and how long to wait after it."""

    def __init__(
        self,
        policy: PacingPolicy,
        read_pressure: Callable[[], PressureReading | None],
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
        utc_now: Callable[[], datetime] = lambda: datetime.now(UTC),
        initial_factor: float = INITIAL_FACTOR,
    ) -> None:
        self.policy = policy
        self._read = read_pressure
        self._clock = clock
        self._sleep = sleep
        self._utc_now = utc_now
        self.factor = initial_factor
        self.window = self._window()
        self.governor = IopsGovernor(self.budget_iops(), clock=clock, sleep=sleep)
        self.reason: str | None = None
        self.last: PressureReading | None = None
        self.throttled: dict[str, float] = {}
        self.samples = 0
        self.pauses = 0
        self._heavy: str | None = None
        self._sampled_at: float | None = None
        self._backoff = PAUSE_SECONDS
        self._own_blocks = 0.0

    @classmethod
    def unpaced(
        cls, batch_rows: int, *, sleep: Callable[[float], None] = time.sleep
    ) -> CompactionPacer:
        """Full batches, no ceiling worth the name, no readings: for tests and tools."""

        policy = PacingPolicy(
            provisioned_iops=10**12,
            day_share=1.0,
            quiet_share=1.0,
            quiet_hours=None,
            max_batch_rows=batch_rows,
            limits=PressureLimits(1, 1, 1.0, 1.0),
        )
        return cls(policy, lambda: None, sleep=sleep, initial_factor=1.0)

    def _window(self) -> str:
        return "quiet" if in_quiet_hours(self._utc_now().hour, self.policy.quiet_hours) else "day"

    def ceiling_iops(self) -> float:
        share = self.policy.quiet_share if self.window == "quiet" else self.policy.day_share
        return self.policy.provisioned_iops * share

    def budget_iops(self) -> float:
        return self.ceiling_iops() * self.factor

    def scaled(self, maximum: int, minimum: int) -> int:
        """``maximum`` scaled to the current rate, floored at ``minimum`` but never above."""

        return min(max(round(maximum * self.factor), minimum), maximum)

    def batch_rows(self) -> int:
        return self.scaled(self.policy.max_batch_rows, MIN_BATCH_ROWS)

    @property
    def throttled_seconds(self) -> float:
        return sum(self.throttled.values())

    def after_batch(
        self, ios: float, checkpoint: Callable[[], None], *, blocks_read: float = 0.0
    ) -> None:
        """Adjust to the current pressure, pause while it is heavy, then pay for ``ios``.

        ``blocks_read`` is this batch's own reads, taken out of the server-wide
        rate so compaction does not throttle on itself.
        """

        self._own_blocks += blocks_read
        self._observe(force=False)
        while self._heavy is not None:
            self._pause(self._heavy, checkpoint)
            self._observe(force=True)
        slept = self.governor.charge(ios, checkpoint)
        if slept > 0:
            self._account(self.reason or CEILING, slept)

    def _observe(self, *, force: bool) -> None:
        now = self._clock()
        if not force and self._sampled_at is not None:
            if now - self._sampled_at < self.policy.sample_seconds:
                return
        previous, self._sampled_at = self._sampled_at, now
        reading = self._read()
        own, self._own_blocks = self._own_blocks, 0.0
        if reading is not None and reading.blks_read_per_second is not None and previous:
            others = reading.blks_read_per_second - own / max(now - previous, 1e-3)
            reading = replace(reading, blks_read_per_second=max(others, 0.0))
        self.samples += 1
        self.last = reading
        self.window = self._window()
        limits = self.policy.limits
        if reading is None:
            self._heavy = None
            self.reason = NO_READING if self.factor < 1 else None
        elif heavy := limits.exceeded(reading, HEAVY_MULTIPLE):
            self._heavy = self.reason = heavy
            self.factor = MIN_FACTOR
        elif busy := limits.exceeded(reading):
            self._heavy = None
            self.reason = busy
            self.factor = max(self.factor * DECREASE, MIN_FACTOR)
        else:
            self._heavy = None
            self.factor = min(self.factor * INCREASE, 1.0)
            if self.factor >= 1.0:
                self.reason = None
        if self._heavy is None:
            self._backoff = PAUSE_SECONDS
        self.governor.set_budget(self.budget_iops())

    def _pause(self, reason: str, checkpoint: Callable[[], None]) -> None:
        pause = self._backoff
        remaining = pause
        while remaining > 0:
            step = min(remaining, PAUSE_SLICE_SECONDS)
            self._sleep(step)
            remaining -= step
            checkpoint()
        self.pauses += 1
        self._account(reason, pause)
        self._backoff = min(pause * 2, MAX_PAUSE_SECONDS)

    def _account(self, reason: str, seconds: float) -> None:
        self.throttled[reason] = self.throttled.get(reason, 0.0) + seconds

    def as_json(self) -> dict[str, Any]:
        """The pacing state and history for the run's progress and ``/metrics``."""

        return {
            "window": self.window,
            "ceiling_iops": round(self.ceiling_iops(), 1),
            "budget_iops": round(self.budget_iops(), 1),
            "rate_factor": round(self.factor, 4),
            "batch_rows": self.batch_rows(),
            "reason": self.reason,
            "pressure": None if self.last is None else self.last.as_json(),
            "samples": self.samples,
            "pauses": self.pauses,
            "estimated_ios": round(self.governor.spent, 1),
            "throttled_seconds": {
                reason: round(seconds, 3) for reason, seconds in sorted(self.throttled.items())
            },
        }


__all__ = [
    "CEILING",
    "HEAVY_MULTIPLE",
    "MIN_BATCH_ROWS",
    "MIN_FACTOR",
    "NO_READING",
    "PRESSURE_SQL",
    "CompactionPacer",
    "PacingPolicy",
    "PressureLimits",
    "PressureReading",
    "PressureSampler",
    "in_quiet_hours",
    "parse_quiet_hours",
]
