"""Low-cardinality telemetry for the shared run lifecycle.

The phase gauge is set from one grouped query per kind across every scope,
deliberately. The metric it replaces was ``STALE_RUNS.set(count)`` called
inside a per-branch loop, so the last branch swept overwrote every earlier
branch's number and the gauge reported zero exactly when branches existed.
"""

from __future__ import annotations

import logging
from collections.abc import Callable

from prometheus_client import Counter, Gauge

logger = logging.getLogger(__name__)

RUNS_BY_PHASE = Gauge(
    "lodge_runs_by_phase",
    "Active background runs by kind and lifecycle phase.",
    ("kind", "phase"),
)
RUN_RECOVERY_DISPATCHES = Counter(
    "lodge_run_recovery_dispatches_total",
    "Queued broker offers sent by recovery because no worker claimed the last one.",
    ("kind",),
)
RUN_RECOVERY_TURNS = Counter(
    "lodge_run_recovery_turns_total",
    "Queued broker offers sent by recovery to runs that had been waiting for admission.",
    ("kind",),
)
RUN_RECOVERY_OFFERS_PENDING = Counter(
    "lodge_run_recovery_offers_pending_total",
    "Expired dispatch reservations renewed without a send because the run's "
    "previous broker offer was still undelivered.",
    ("kind",),
)
RUN_STALLS = Counter(
    "lodge_run_stalls_total",
    "Runs newly flagged as stalled: alive but not progressing.",
    ("kind",),
)
RUN_DEADLINE_FAILURES = Counter(
    "lodge_run_deadline_failures_total",
    "Runs failed for exceeding their declared maximum duration.",
    ("kind",),
)
RUN_DEADLINE_CONTINUED = Counter(
    "lodge_run_deadline_continued_total",
    "Runs that reached their declared maximum duration while making progress "
    "and ended in the kind's own continuing outcome instead of failing.",
    ("kind",),
)
RUN_ATTEMPT_CAP_FAILURES = Counter(
    "lodge_run_attempt_cap_failures_total",
    "Runs failed for exhausting their attempt budget.",
    ("kind",),
)
RUN_INTERRUPTED_FAILURES = Counter(
    "lodge_run_interrupted_failures_total",
    "Dead runs their kind failed as interrupted instead of replaying them.",
    ("kind",),
)
RUN_RECOVERY_TRUNCATED = Counter(
    "lodge_run_recovery_truncated",
    "Recovery ticks that hit a kind's global action budget.",
    ("kind",),
)


def _safe(callback: Callable[[], None]) -> None:
    """Telemetry must never take down the sweep that emits it."""

    try:
        callback()
    except Exception:
        logger.debug("run lifecycle metric update failed", exc_info=True)


def record_phase_counts(kind: str, counts: dict[str, int]) -> None:
    def _record() -> None:
        for phase, count in counts.items():
            RUNS_BY_PHASE.labels(kind=kind, phase=phase).set(count)

    _safe(_record)


def record_recovery_dispatches(kind: str, count: int) -> None:
    if count:
        _safe(lambda: RUN_RECOVERY_DISPATCHES.labels(kind=kind).inc(count))


def record_recovery_turns(kind: str, count: int) -> None:
    if count:
        _safe(lambda: RUN_RECOVERY_TURNS.labels(kind=kind).inc(count))


def record_recovery_offers_pending(kind: str, count: int) -> None:
    if count:
        _safe(lambda: RUN_RECOVERY_OFFERS_PENDING.labels(kind=kind).inc(count))


def record_stalls(kind: str, count: int) -> None:
    if count:
        _safe(lambda: RUN_STALLS.labels(kind=kind).inc(count))


def record_deadline_failures(kind: str, count: int) -> None:
    if count:
        _safe(lambda: RUN_DEADLINE_FAILURES.labels(kind=kind).inc(count))


def record_deadline_continued(kind: str, count: int) -> None:
    if count:
        _safe(lambda: RUN_DEADLINE_CONTINUED.labels(kind=kind).inc(count))


def record_attempt_cap_failures(kind: str, count: int) -> None:
    if count:
        _safe(lambda: RUN_ATTEMPT_CAP_FAILURES.labels(kind=kind).inc(count))


def record_interrupted_failures(kind: str, count: int) -> None:
    if count:
        _safe(lambda: RUN_INTERRUPTED_FAILURES.labels(kind=kind).inc(count))


def record_recovery_truncated(kind: str) -> None:
    _safe(lambda: RUN_RECOVERY_TRUNCATED.labels(kind=kind).inc())


__all__ = [
    "RUNS_BY_PHASE",
    "RUN_ATTEMPT_CAP_FAILURES",
    "RUN_DEADLINE_CONTINUED",
    "RUN_DEADLINE_FAILURES",
    "RUN_INTERRUPTED_FAILURES",
    "RUN_RECOVERY_DISPATCHES",
    "RUN_RECOVERY_OFFERS_PENDING",
    "RUN_RECOVERY_TURNS",
    "RUN_RECOVERY_TRUNCATED",
    "RUN_STALLS",
    "record_attempt_cap_failures",
    "record_deadline_continued",
    "record_deadline_failures",
    "record_interrupted_failures",
    "record_phase_counts",
    "record_recovery_offers_pending",
    "record_recovery_dispatches",
    "record_recovery_turns",
    "record_recovery_truncated",
    "record_stalls",
]
