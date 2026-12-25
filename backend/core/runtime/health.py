"""One answer to "is this run healthy", shared by the API, the UI and the agent.

There was already a ``run_is_stalled`` in this codebase. It was computed on
read in exactly one place and never reached a human who did not think to ask
the agent. This is the same idea with one implementation and one caller shape:
every run Read model embeds :class:`RunHealth`, so "stalled" is a state an
operator sees rather than a question they have to know to ask.

Pure: no session, no clock reads beyond ``now``. Give it a row.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Optional

from sqlmodel import SQLModel

from backend.core.runtime.contract import RunKind, RunPhase
from backend.models.base import utcnow


class RunHealth(SQLModel):
    """The lifecycle half of a run, for embedding in a Read model."""

    kind: str
    run_id: uuid.UUID
    status: str
    phase: RunPhase
    #: True when nothing has moved for longer than the kind's declared
    #: window, whether or not the sweep has flipped the status yet. A read is
    #: allowed to be more current than the last tick.
    stalled: bool
    lease_live: bool
    seconds_since_progress: Optional[float]
    seconds_since_heartbeat: Optional[float]
    deadline_at: Optional[datetime]
    seconds_remaining: Optional[float]
    attempt_count: int
    max_attempts: int
    blocked_reason: Optional[str]
    failure_kind: Optional[str]
    work_units_done: int
    work_units_total: Optional[int]
    work_unit: str


def _as_utc(value: Any) -> Optional[datetime]:
    """Normalize a timestamp for comparison.

    ``TimestampMixin.created_at`` is a naive column while the lease columns
    are timezone-aware, so a health read that compared them directly would
    raise. Naive values are UTC by convention here: every writer in this
    codebase stamps :func:`backend.models.base.utcnow`.
    """

    if not isinstance(value, datetime):
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _seconds_since(reference: Optional[datetime], now: datetime) -> Optional[float]:
    if reference is None:
        return None
    return (now - reference).total_seconds()


def run_health(kind: RunKind, run: Any, *, now: Optional[datetime] = None) -> RunHealth:
    """Describe one run's lifecycle state from its own row."""

    now = now or utcnow()
    status = str(getattr(run, kind.status_field))
    phase = kind.statuses.phase(status)

    lease_expires_at = _as_utc(getattr(run, "lease_expires_at", None))
    heartbeat_at = _as_utc(getattr(run, "heartbeat_at", None))
    first_claimed_at = _as_utc(getattr(run, "first_claimed_at", None))
    deadline_at = _as_utc(getattr(run, "deadline_at", None))
    created_at = _as_utc(getattr(run, kind.created_at_field, None))
    # A run that has never reported progress is measured from the moment it
    # was first claimed, and a run with neither timestamp (a pre-adoption row)
    # is never declared stalled rather than being declared stalled wrongly.
    progress_at = _as_utc(getattr(run, "progress_at", None)) or first_claimed_at

    lease_live = lease_expires_at is not None and lease_expires_at > now

    if phase is RunPhase.STALLED:
        stalled = True
    elif phase is RunPhase.RUNNING:
        stalled = progress_at is not None and now - progress_at > kind.stall_after
    elif phase is RunPhase.QUEUED:
        stalled = created_at is not None and now - created_at > kind.queued_stall_after
    else:
        stalled = False

    return RunHealth(
        kind=kind.name,
        run_id=getattr(run, "id"),
        status=status,
        phase=phase,
        stalled=stalled,
        lease_live=lease_live,
        seconds_since_progress=_seconds_since(progress_at, now),
        seconds_since_heartbeat=_seconds_since(heartbeat_at, now),
        deadline_at=deadline_at,
        seconds_remaining=(
            None if deadline_at is None else (deadline_at - now).total_seconds()
        ),
        attempt_count=int(getattr(run, "attempt_count", 0) or 0),
        max_attempts=kind.max_attempts,
        blocked_reason=getattr(run, "blocked_reason", None),
        failure_kind=getattr(run, "failure_kind", None),
        work_units_done=int(getattr(run, "work_units_done", 0) or 0),
        work_units_total=getattr(run, "work_units_total", None),
        work_unit=kind.work_unit,
    )


__all__ = ["RunHealth", "run_health"]
