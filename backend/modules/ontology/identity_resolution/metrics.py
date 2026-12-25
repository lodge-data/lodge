"""Low-cardinality Prometheus telemetry for durable resolution execution."""

from __future__ import annotations

import logging
from collections.abc import Callable

from prometheus_client import Counter, Gauge, Histogram

logger = logging.getLogger(__name__)

CHECKPOINT_ACCESS = Counter(
    "lodge_entity_resolution_checkpoint_access_total",
    "Resolution checkpoint lookups by bounded kind and result.",
    ("kind", "result"),
)
CHECKPOINT_WRITES = Counter(
    "lodge_entity_resolution_checkpoint_writes_total",
    "Completed resolution checkpoints by bounded kind.",
    ("kind",),
)
CHECKPOINT_BYTES = Histogram(
    "lodge_entity_resolution_checkpoint_bytes",
    "Compressed bytes per resolution checkpoint.",
    ("kind",),
    buckets=(512, 2048, 8192, 32768, 131072, 524288, 2097152, float("inf")),
)
STALE_RUNS = Gauge(
    "lodge_entity_resolution_stale_runs",
    "Resolution runs discovered without a live worker lease.",
)
CRASH_LOOPED_RUNS = Counter(
    "lodge_entity_resolution_crash_looped_runs_total",
    "Resolution runs failed because their worker died repeatedly without finishing.",
)
RECOVERY_DISPATCHES = Counter(
    "lodge_entity_resolution_recovery_dispatches_total",
    "Stale resolution runs redispatched for fenced recovery.",
)


def record_checkpoint_access(*, kind: str, hit: bool) -> None:
    _safe(lambda: CHECKPOINT_ACCESS.labels(kind=kind, result="hit" if hit else "miss").inc())


def record_checkpoint_write(*, kind: str, size: int) -> None:
    def _record() -> None:
        CHECKPOINT_WRITES.labels(kind=kind).inc()
        CHECKPOINT_BYTES.labels(kind=kind).observe(size)

    _safe(_record)


def record_stale_run_dispatches(count: int) -> None:
    def _record() -> None:
        STALE_RUNS.set(count)
        if count:
            RECOVERY_DISPATCHES.inc(count)

    _safe(_record)


def record_crash_looped_run() -> None:
    _safe(CRASH_LOOPED_RUNS.inc)


def _safe(callback: Callable[[], None]) -> None:
    try:
        callback()
    except Exception:
        logger.debug("identity-resolution metric update failed", exc_info=True)


__all__ = [
    "record_checkpoint_access",
    "record_checkpoint_write",
    "record_crash_looped_run",
    "record_stale_run_dispatches",
]
