"""Partition specs for time-partitioned assets.

A partitioned asset materializes one row per partition key (one
per hour, one per day, etc.). The runtime calls the
compute function once per partition, injecting the partition key
via :class:`RunContext.partition_key`. Backfill invokes a
range of partitions; the scheduler (sensed on top) invokes
the current partition only.

This module owns the partition-spec classes + a helper that
enumerates keys in a window. The runner/policy integration
receives only the minimal wiring to carry a partition_key
through RunContext — partition-aware scheduling (pick only the
latest partition, or the missing partitions) lives in the
backfill layer.

Keys are ISO-like strings for sorting + readability:

- Hourly: ``2026-04-19T14`` (UTC, to the hour).
- Daily: ``2026-04-19`` (UTC date).

The simple text representation keeps them safe to use as
dict keys, URL path segments, and log tokens. No timezone suffix
because partitions are always UTC — declaring them in a local
tz would create DST boundary hazards.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from typing import Iterable


class PartitionSpec(ABC):
    """Abstract base. Concrete subtypes emit partition keys for
    a given window + map a timestamp back to its containing
    partition key. Implementations are pure (no DB, no state) so
    they're trivially unit-testable."""

    @abstractmethod
    def key_for(self, dt: datetime) -> str:
        """The partition key that contains ``dt``."""

    @abstractmethod
    def keys_in(self, since: datetime, until: datetime) -> tuple[str, ...]:
        """Every partition key whose window intersects
        ``[since, until)``. Inclusive of the partition containing
        ``since`` and exclusive of the one containing ``until``
        unless ``until`` exactly coincides with a boundary. Returns
        chronologically ordered."""


def _utc(dt: datetime) -> datetime:
    """Normalize a datetime to aware UTC — same pattern as the
    other timestamp-handling modules (email digest cadence,
    freshness policy). Naive inputs are treated as UTC since the
    whole codebase writes via ``utcnow()``."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


@dataclass(frozen=True)
class HourlyPartitionSpec(PartitionSpec):
    """One partition per UTC hour. ``start`` is the first partition
    the asset supports — keys_in never emits a key earlier than
    this, even if the caller asks for a longer window."""

    start: datetime

    def __post_init__(self) -> None:
        # Reject non-hour-aligned ``start`` rather than silently
        # truncate. Silent truncation would decouple dataclass
        # equality (raw field compare) from effective behavior
        # (hour-truncated), making specs used as cache keys or
        # equality-compared across call sites subtly wrong.
        if self.start.minute or self.start.second or self.start.microsecond:
            raise ValueError(f"HourlyPartitionSpec.start must be hour-aligned; got {self.start!r}")

    def key_for(self, dt: datetime) -> str:
        d = _utc(dt).replace(minute=0, second=0, microsecond=0)
        return d.strftime("%Y-%m-%dT%H")

    def keys_in(self, since: datetime, until: datetime) -> tuple[str, ...]:
        start = max(
            _utc(since).replace(minute=0, second=0, microsecond=0),
            _utc(self.start).replace(minute=0, second=0, microsecond=0),
        )
        until_aware = _utc(until)
        keys: list[str] = []
        cur = start
        while cur < until_aware:
            keys.append(cur.strftime("%Y-%m-%dT%H"))
            cur += timedelta(hours=1)
        return tuple(keys)


@dataclass(frozen=True)
class DailyPartitionSpec(PartitionSpec):
    """One partition per UTC calendar day."""

    start: date

    def key_for(self, dt: datetime) -> str:
        return _utc(dt).date().isoformat()

    def keys_in(self, since: datetime, until: datetime) -> tuple[str, ...]:
        first = max(_utc(since).date(), self.start)
        last_exclusive = _utc(until).date()
        # When ``until`` is exactly midnight UTC, its date is the
        # boundary — we exclude that day (the partition hasn't
        # finished). When ``until`` is mid-day, we include today
        # through ``today`` because partially-elapsed daily
        # partitions are still materializable.
        if _utc(until).time() != time(0, 0):
            last_exclusive = last_exclusive + timedelta(days=1)
        keys: list[str] = []
        cur = first
        while cur < last_exclusive:
            keys.append(cur.isoformat())
            cur = cur + timedelta(days=1)
        return tuple(keys)


def keys_iter(spec: PartitionSpec, since: datetime, until: datetime) -> Iterable[str]:
    """Functional alias — some callers prefer an iter over a
    tuple when walking millions of partitions. Currently both
    concrete specs are materialized eagerly (small windows in
    practice); this wrapper lets backfill opt into
    streaming without a spec API change."""
    yield from spec.keys_in(since, until)


__all__ = [
    "DailyPartitionSpec",
    "HourlyPartitionSpec",
    "PartitionSpec",
    "keys_iter",
]
