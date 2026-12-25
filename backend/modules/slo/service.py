"""Scheduled-task SLO derivation.

The scheduler writes one ``ScheduledTaskState`` row per registered
task. This module turns those rows + the task registry into an
operator-facing health signal: ``healthy`` / ``stale`` / ``failing``
/ ``running`` / ``unknown``.

Design:

- **Pure functions only.** ``compute_task_status`` and
  ``compute_overview`` take their full input via arguments and have
  no DB access. The endpoint layer (:mod:`backend.api.admin.operations.slo`) is
  the only piece that talks to the session.

- **Time injected, not read from ``datetime.now``.** Status is
  entirely a function of the input snapshot; tests pin ``now`` to
  deterministic timestamps so "stale after 2× cron period" can be
  asserted without sleeping.

- **Staleness uses the cron-computed ``next_run_at``.** We don't
  re-derive the cron period from the expression — that's the
  scheduler's job, and reproducing the croniter logic here would
  diverge on edge cases (DST, leap seconds, minute-aligned vs.
  sub-minute cron, etc.). Instead we grant one full cron period
  after ``next_run_at`` as the "just-missed, not yet stuck" window;
  past that we flag stale. First-period tolerance is computed as
  ``next_run_at - last_run_at`` — the scheduler's own interval.

- **In-flight status has a wedge guard.** A ``queued``, ``running``,
  or ``cancelling`` row older than the wedge window is treated as
  ``stale`` (its worker message was lost, or the process running it
  crashed and left the row in flight). Default wedge is 30 minutes
  but tasks can override via ``PeriodicTask.running_timeout`` —
  ``backup_daily`` does this because pg_dump legitimately runs close
  to its timeout on large databases and would otherwise produce a
  guaranteed nightly false alarm.

Disabled tasks are always ``healthy``. No scheduler runs them →
stale is meaningless; but reporting them as ``unknown`` would
bloat the operator's "problem count."
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Optional

from backend.core.ops.scheduled_tasks import (
    IN_FLIGHT_STATUSES,
    PeriodicTask,
    ensure_aware,
    last_progress_at,
)
from backend.models.operations.scheduled_task_states import ScheduledTaskState

STATUS_HEALTHY = "healthy"
STATUS_STALE = "stale"
STATUS_FAILING = "failing"
STATUS_RUNNING = "running"
STATUS_UNKNOWN = "unknown"


# DSN-style secret scrub: ``postgres://user:PASSWORD@host:port/db`` or
# ``redis://:PASSWORD@host`` would otherwise surface in ``last_error``
# when a handler raises OperationalError / ConnectionError and
# psycopg2's exception string carries the credential. Admin-gated
# viewers still shouldn't see raw creds — those are exfiltration-
# worthy (think: admin compromised, grep /admin/slo for db DSN,
# pivot to the DB).
_DSN_SECRET_RE = re.compile(r"(://[^:@/\s]+:)[^@\s]+(@)")


def _scrub_error(text: Optional[str]) -> Optional[str]:
    """Redact DSN-embedded passwords in a ``last_error`` string."""
    if text is None:
        return None
    return _DSN_SECRET_RE.sub(r"\1***\2", text)


# If we have no next_run_at (e.g. first tick hasn't persisted state
# yet) AND last_run_at is more than this old, flag stale. Covers the
# case of a task that was registered but whose scheduler never
# actually ran.
_NO_STATE_GRACE = timedelta(hours=1)


@dataclass(frozen=True)
class SloTask:
    """One row in the SLO table.

    ``stale_threshold_at`` is the wall-clock moment at which this
    task would have flipped to ``stale`` given its current state.
    Rendering it lets the admin UI show "stale in 3m" tooltips
    without recomputing the logic client-side.
    """

    task_name: str
    description: str
    cron: str
    enabled: bool
    status: str
    last_run_at: Optional[datetime]
    last_status: Optional[str]
    last_error: Optional[str]
    last_duration_ms: Optional[int]
    next_run_at: Optional[datetime]
    stale_threshold_at: Optional[datetime]


@dataclass(frozen=True)
class SloSummary:
    """Per-status count roll-up for the header strip."""

    total: int
    healthy: int
    stale: int
    failing: int
    running: int
    unknown: int


@dataclass(frozen=True)
class SloOverview:
    summary: SloSummary
    tasks: tuple[SloTask, ...]


def _cron_interval(state: Optional[ScheduledTaskState]) -> Optional[timedelta]:
    """Best-effort cron period from two consecutive scheduled points.

    Uses ``next_run_at - last_run_at``. If either is missing returns
    ``None`` and callers fall back to a generic grace window.
    """
    if state is None:
        return None
    last = ensure_aware(state.last_run_at)
    nxt = ensure_aware(state.next_run_at)
    if last is None or nxt is None:
        return None
    interval = nxt - last
    # Zero or negative intervals would make the "granted one extra
    # period" math flip to "already stale" — defend against a
    # clock-skew produced row.
    if interval <= timedelta(0):
        return None
    return interval


def compute_task_status(
    task: PeriodicTask,
    state: Optional[ScheduledTaskState],
    now: datetime,
) -> SloTask:
    """Derive the single-task health record."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    last_run_at = ensure_aware(state.last_run_at) if state else None
    next_run_at = ensure_aware(state.next_run_at) if state else None
    last_status = state.last_status if state else None
    last_error = _scrub_error(state.last_error if state else None)
    last_duration_ms = state.last_duration_ms if state else None

    status: str
    stale_threshold: Optional[datetime] = None

    if not task.enabled:
        status = STATUS_HEALTHY
    elif state is None or last_run_at is None:
        # Registered but never run. Grant the grace window before
        # flagging.
        status = STATUS_UNKNOWN
        stale_threshold = None  # no reference point yet
    elif last_status in IN_FLIGHT_STATUSES:
        # Same anchor and window reconcile_interrupted_runs uses, so a run
        # reads stale here exactly when the scheduler would close it out. A
        # queued run counts: a worker-dispatched task sits queued until a
        # worker starts it, and a lost message must not read healthy.
        wedge = (last_progress_at(state) or last_run_at) + task.running_window()
        if now >= wedge:
            status = STATUS_STALE
        else:
            status = STATUS_RUNNING
        stale_threshold = wedge
    elif last_status == "failure":
        status = STATUS_FAILING
        # Even a failing task has a stale threshold — if the
        # scheduler stops running it entirely, we want to flip to
        # stale so the operator knows the scheduler itself is
        # broken, not just the handler.
        interval = _cron_interval(state)
        if next_run_at is not None and interval is not None:
            stale_threshold = next_run_at + interval
    else:
        # last_status == "success" (or any unknown success-like value).
        interval = _cron_interval(state)
        if next_run_at is None:
            # We successfully ran once but never computed a next
            # tick. Fall back to the generic grace window anchored
            # on last_run_at.
            threshold = last_run_at + _NO_STATE_GRACE
            status = STATUS_STALE if now >= threshold else STATUS_HEALTHY
            stale_threshold = threshold
        elif interval is not None:
            threshold = next_run_at + interval
            status = STATUS_STALE if now >= threshold else STATUS_HEALTHY
            stale_threshold = threshold
        else:
            # next_run_at present but interval unknown — use the
            # generic grace.
            threshold = next_run_at + _NO_STATE_GRACE
            status = STATUS_STALE if now >= threshold else STATUS_HEALTHY
            stale_threshold = threshold

    return SloTask(
        task_name=task.name,
        description=task.description,
        cron=task.cron,
        enabled=task.enabled,
        status=status,
        last_run_at=last_run_at,
        last_status=last_status,
        last_error=last_error,
        last_duration_ms=last_duration_ms,
        next_run_at=next_run_at,
        stale_threshold_at=stale_threshold,
    )


def compute_overview(
    tasks: list[PeriodicTask],
    states: dict[str, ScheduledTaskState],
    now: datetime,
) -> SloOverview:
    """Roll up every task + its optional state into an overview."""
    rows: list[SloTask] = []
    counts = {
        STATUS_HEALTHY: 0,
        STATUS_STALE: 0,
        STATUS_FAILING: 0,
        STATUS_RUNNING: 0,
        STATUS_UNKNOWN: 0,
    }
    for task in tasks:
        row = compute_task_status(task, states.get(task.name), now)
        rows.append(row)
        counts[row.status] = counts.get(row.status, 0) + 1

    summary = SloSummary(
        total=len(rows),
        healthy=counts[STATUS_HEALTHY],
        stale=counts[STATUS_STALE],
        failing=counts[STATUS_FAILING],
        running=counts[STATUS_RUNNING],
        unknown=counts[STATUS_UNKNOWN],
    )
    return SloOverview(summary=summary, tasks=tuple(rows))
