"""Claiming, fencing and terminalizing a run.

Two invariants are load bearing here, and both are enforced in SQL rather than
in Python, because every place they were enforced in Python is a place they
were eventually skipped:

**F1. Every write to a claimed run row carries ``WHERE lease_token = :mine``
and inspects rowcount.** Zero rows means the lease is gone: raise
:class:`RunLeaseLost` and abort. Terminal writes included -- four of the five
subsystems terminalized by primary key with no token predicate, which is how a
zombie worker stamps ``completed`` over a run somebody else owns.

**F2. ``queued`` implies ``lease_token IS NULL``**, and no path returns a
claimed row to ``queued`` while its lease is live. :func:`requeue_run` is the
only supported way back, and it refuses a live lease. A requeue that ignored
the lease is the one deterministic double-dispatch an operator could
reproduce on demand: merge, wait for the lease TTL, click merge again.

Nothing here commits. The caller owns the transaction, so a claim can be taken
in the same transaction as the subsystem's own admission control and both land
or neither does, and the caller commits before it starts work or dispatches.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Union, cast

from sqlalchemy import ColumnElement, func, update
from sqlalchemy.engine import CursorResult
from sqlmodel import Session, select

from backend.core.runtime import delivery_outcome
from backend.core.runtime.contract import (
    BLOCKED_REASON_MAX_LENGTH,
    FAILURE_ERROR,
    FAILURE_KINDS,
    RunKind,
    run_column,
)
from backend.models.base import utcnow

#: Why a claim was refused. Closed set so callers can branch, and so
#: ``blocked_reason`` stays greppable instead of becoming free prose.
REFUSED_MISSING = "missing"
REFUSED_TERMINAL = "terminal"
REFUSED_LEASE_LIVE = "lease_live"
REFUSED_ATTEMPT_CAP = "attempt_cap_exceeded"
REFUSED_DEADLINE = "deadline_exceeded"
REFUSED_LEASE_SUPERSEDED = "lease_superseded"
REFUSED_NOT_CLAIMABLE = "not_claimable"


class RunLeaseLost(RuntimeError):
    """This worker no longer owns the run it is writing to.

    Raised on rowcount zero from any fenced write. It is not an error to
    swallow: the run belongs to somebody else now, and continuing to work
    means two workers writing the same rows.
    """


@dataclass(frozen=True)
class Claimed:
    """This worker owns the run, with ``lease_token`` as its fencing token."""

    run_id: uuid.UUID
    lease_token: uuid.UUID
    attempt: int


@dataclass(frozen=True)
class Refused:
    """The run was not claimable, with a reason an operator can read."""

    run_id: uuid.UUID
    reason: str
    #: The refusal passed this delivery over and reserved the next offer; the
    #: caller sends that offer once the refusal commits.
    reoffer: bool = False


ClaimResult = Union[Claimed, Refused]


def _dead_lease_clause(kind: RunKind, now: datetime) -> ColumnElement[bool]:
    """Evidence of death, and nothing else (invariant R1).

    A NULL ``lease_expires_at`` on a claimed row counts as dead because
    nobody holds a lease: that is the shape a pre-adoption row abandoned by a
    SIGKILLed worker is left in, and it is the shape a claim never produces.
    Silence -- a stale progress clock -- is deliberately absent from this
    predicate. Silence marks a run stalled; only death authorizes a second
    dispatch.
    """

    expires = run_column(kind, "lease_expires_at")
    return cast(
        "ColumnElement[bool]",
        expires.is_(None) | (expires < now - kind.reclaim_grace),
    )


def claimable_clause(kind: RunKind, now: datetime) -> ColumnElement[bool]:
    status = run_column(kind, kind.status_field)
    deadline = run_column(kind, "deadline_at")
    attempts = run_column(kind, "attempt_count")
    attempt_limit = (
        func.least(run_column(kind, kind.attempt_limit_field), kind.max_attempts)
        if kind.attempt_limit_field is not None
        else kind.max_attempts
    )
    return cast(
        "ColumnElement[bool]",
        (
            status.in_(kind.statuses.queued)
            | (status.in_(kind.statuses.claimed) & _dead_lease_clause(kind, now))
        )
        # A deadline breach is terminal, never a retry. The sweep fails it
        # with a reason; a claim must not resurrect it in the meantime.
        & (deadline.is_(None) | (deadline >= now))
        & (attempts < attempt_limit),
    )


def claim_run(
    session: Session,
    kind: RunKind,
    run_id: uuid.UUID,
    *,
    lease_token: uuid.UUID | None = None,
) -> ClaimResult:
    """Take ownership of a queued run, or of one whose owner is dead.

    Safe to call from anywhere, including a bare actor invocation: the
    predicate refuses a live lease, so a duplicate queue message cannot put a
    second worker on a healthy run. The caller commits before starting work,
    so that the row a reader sees matches the process actually running.

    ``progress_at`` is reset to now on every claim. A reclaimed run gets a
    fresh stall window for its new attempt; ``first_claimed_at`` keeps the
    run's real age, and ``work_units_done`` keeps what earlier attempts did.
    """

    now = utcnow()
    token = lease_token or uuid.uuid4()
    values: dict[str, Any] = {
        kind.status_field: kind.statuses.running,
        "lease_token": token,
        "lease_expires_at": now + kind.lease_ttl,
        "heartbeat_at": now,
        "progress_at": now,
        "first_claimed_at": func.coalesce(run_column(kind, "first_claimed_at"), now),
        # Repair legacy negative counters at the claim boundary. A broken
        # interrupt-handback path once drove this below zero; incrementing the
        # corrupt value made the retry cap ineffective for dozens of claims.
        "attempt_count": func.greatest(run_column(kind, "attempt_count"), 0) + 1,
        "dispatch_expires_at": None,
        "blocked_reason": None,
        "failure_kind": None,
    }
    result = cast(
        "CursorResult[Any]",
        session.execute(
            update(kind.model)
            .where(run_column(kind, "id") == run_id)
            .where(claimable_clause(kind, now))
            .values(**values)
            .returning(run_column(kind, "attempt_count")),
            execution_options={"synchronize_session": False},
        ),
    )
    row = result.first()
    if row is None:
        delivery_outcome.record_refused()
        return Refused(run_id=run_id, reason=_refusal_reason(session, kind, run_id, now))
    delivery_outcome.record_claimed()
    return Claimed(run_id=run_id, lease_token=token, attempt=int(row[0]))


def adopt_run(
    session: Session,
    kind: RunKind,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
) -> ClaimResult:
    """Adopt a lease created by a pre-upgrade recovery message.

    Current recovery reserves dispatch without taking an execution lease, and
    actors call :func:`claim_run`. This compatibility path accepts only a live
    legacy lease token, so a late rolling-deploy message cannot race its owner.
    """

    now = utcnow()
    result = cast(
        "CursorResult[Any]",
        session.execute(
            update(kind.model)
            .where(run_column(kind, "id") == run_id)
            .where(run_column(kind, "lease_token") == lease_token)
            .where(run_column(kind, kind.status_field).in_(kind.statuses.claimed))
            .where(run_column(kind, "lease_expires_at") >= now)
            .values(
                **{
                    kind.status_field: kind.statuses.running,
                    "lease_expires_at": now + kind.lease_ttl,
                    "heartbeat_at": now,
                }
            )
            .returning(run_column(kind, "attempt_count")),
            execution_options={"synchronize_session": False},
        ),
    )
    row = result.first()
    if row is None:
        delivery_outcome.record_refused()
        return Refused(run_id=run_id, reason=REFUSED_LEASE_SUPERSEDED)
    delivery_outcome.record_claimed()
    return Claimed(run_id=run_id, lease_token=lease_token, attempt=int(row[0]))


def _refusal_reason(session: Session, kind: RunKind, run_id: uuid.UUID, now: datetime) -> str:
    """Say why a claim failed, from the row as it stands."""

    selected = [
        run_column(kind, kind.status_field),
        run_column(kind, "lease_expires_at"),
        run_column(kind, "attempt_count"),
        run_column(kind, "deadline_at"),
    ]
    if kind.attempt_limit_field is not None:
        selected.append(run_column(kind, kind.attempt_limit_field))
    row = session.exec(select(*selected).where(run_column(kind, "id") == run_id)).first()
    if row is None:
        return REFUSED_MISSING
    status, lease_expires_at, attempt_count, deadline_at, *limit_value = row
    if status in kind.statuses.terminal:
        return REFUSED_TERMINAL
    if deadline_at is not None and deadline_at < now:
        return REFUSED_DEADLINE
    attempt_limit = min(
        int(limit_value[0]) if limit_value else kind.max_attempts,
        kind.max_attempts,
    )
    if max(0, int(attempt_count or 0)) >= attempt_limit:
        return REFUSED_ATTEMPT_CAP
    if lease_expires_at is not None and lease_expires_at >= now - kind.reclaim_grace:
        return REFUSED_LEASE_LIVE
    # Reached only for a status the shared lifecycle does not manage, such as
    # a subsystem's ``cancelling``.
    return REFUSED_NOT_CLAIMABLE


def refuse_claim(
    session: Session,
    kind: RunKind,
    run_id: uuid.UUID,
    reason: str,
) -> Refused:
    """Record why a run is not running, without claiming it.

    For a subsystem's own admission control. A purge starved behind a live
    materialization used to sit at ``queued`` with an empty progress blob and
    no error, indistinguishable from a lost queue message; writing the reason
    is the whole difference. Only touches rows that are not terminal, and
    never touches the lease.
    """

    session.execute(
        update(kind.model)
        .where(run_column(kind, "id") == run_id)
        .where(run_column(kind, kind.status_field).in_(kind.statuses.active))
        .values(blocked_reason=reason[:BLOCKED_REASON_MAX_LENGTH]),
        execution_options={"synchronize_session": False},
    )
    delivery_outcome.record_refused()
    return Refused(run_id=run_id, reason=reason)


def fenced_update(
    session: Session,
    kind: RunKind,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    values: dict[str, Any],
) -> None:
    """Write to a claimed run, or raise :class:`RunLeaseLost` (invariant F1)."""

    result = cast(
        "CursorResult[Any]",
        session.execute(
            update(kind.model)
            .where(run_column(kind, "id") == run_id)
            .where(run_column(kind, "lease_token") == lease_token)
            .where(run_column(kind, kind.status_field).in_(kind.statuses.claimed))
            .values(**values),
            execution_options={"synchronize_session": False},
        ),
    )
    if not result.rowcount:
        raise RunLeaseLost(f"{kind.name} run {run_id} lease was superseded")


def _terminal_values(
    kind: RunKind,
    *,
    status: str,
    failure_kind: str | None,
    error: str | None,
    extra: dict[str, Any] | None,
) -> dict[str, Any]:
    if status not in kind.statuses.terminal:
        raise ValueError(f"{status!r} is not a terminal status for {kind.name}")
    if failure_kind is not None and failure_kind not in FAILURE_KINDS:
        raise ValueError(f"unknown failure kind {failure_kind!r}")
    values: dict[str, Any] = {
        kind.status_field: status,
        # Clearing the token IS the fence: every later write by the old owner
        # compares against NULL, matches nothing, and raises RunLeaseLost.
        "lease_token": None,
        "lease_expires_at": None,
        "failure_kind": failure_kind,
        "blocked_reason": None,
    }
    if kind.completed_at_field is not None:
        values[kind.completed_at_field] = utcnow()
    if error is not None and kind.error_field is not None:
        values[kind.error_field] = error
    values.update(extra or {})
    return values


def complete_run(
    session: Session,
    kind: RunKind,
    run_id: uuid.UUID,
    *,
    lease_token: uuid.UUID,
    status: str,
    values: dict[str, Any] | None = None,
) -> None:
    """Record success, fenced. ``status`` is the subsystem's own literal."""

    fenced_update(
        session,
        kind,
        run_id,
        lease_token,
        _terminal_values(kind, status=status, failure_kind=None, error=None, extra=values),
    )


def fail_run(
    session: Session,
    kind: RunKind,
    run_id: uuid.UUID,
    *,
    lease_token: uuid.UUID,
    error: str,
    failure_kind: str = FAILURE_ERROR,
    status: str | None = None,
    values: dict[str, Any] | None = None,
) -> None:
    """Record failure with a machine-readable reason, fenced."""

    fenced_update(
        session,
        kind,
        run_id,
        lease_token,
        _terminal_values(
            kind,
            status=status or kind.statuses.failed,
            failure_kind=failure_kind,
            error=error,
            extra=values,
        ),
    )


def cancel_run(
    session: Session,
    kind: RunKind,
    run_id: uuid.UUID,
    *,
    lease_token: uuid.UUID,
    status: str,
    values: dict[str, Any] | None = None,
) -> None:
    """Record operator cancellation, fenced."""

    fenced_update(
        session,
        kind,
        run_id,
        lease_token,
        _terminal_values(kind, status=status, failure_kind=None, error=None, extra=values),
    )


def force_fail_run(
    session: Session,
    kind: RunKind,
    run_id: uuid.UUID,
    *,
    error: str,
    failure_kind: str | None,
    status: str | None = None,
    values: dict[str, Any] | None = None,
) -> bool:
    """Terminalize a run nobody can be trusted to terminalize itself.

    The single unfenced write in this module, and the only caller is the
    recovery sweep, for deadline and attempt-cap breaches. It is safe
    precisely because it clears the lease: a worker blocked inside libpq that
    can never reach a checkpoint will fail F1 on its next write and abort,
    which is what makes a deadline enforceable rather than advisory.

    ``failure_kind`` may be ``None``: a kind whose deadline policy
    (:func:`backend.core.runtime.contract.deadline_breach_outcome`) decided a
    breach made with progress is not itself a failure still needs this
    unfenced write to terminalize the row, just with no failure recorded.
    """

    result = cast(
        "CursorResult[Any]",
        session.execute(
            update(kind.model)
            .where(run_column(kind, "id") == run_id)
            .where(run_column(kind, kind.status_field).in_(kind.statuses.active))
            .values(
                **_terminal_values(
                    kind,
                    status=status or kind.statuses.failed,
                    failure_kind=failure_kind,
                    error=error,
                    extra=values,
                )
            ),
            execution_options={"synchronize_session": False},
        ),
    )
    return bool(result.rowcount)


def requeue_run(
    session: Session,
    kind: RunKind,
    run_id: uuid.UUID,
    *,
    status: str | None = None,
) -> bool:
    """Return a run to ``queued``, but only when no live lease owns it (F2).

    Returns False when a worker still holds the run, which is the answer a
    "retry" button needs: the work is already in flight, and resetting the row
    under it puts a second worker on the same rows.
    """

    now = utcnow()
    lease_expires = run_column(kind, "lease_expires_at")
    result = cast(
        "CursorResult[Any]",
        session.execute(
            update(kind.model)
            .where(run_column(kind, "id") == run_id)
            .where(run_column(kind, kind.status_field).in_(kind.statuses.active))
            .where(lease_expires.is_(None) | (lease_expires < now))
            .values(
                **{
                    kind.status_field: status or kind.statuses.queued[0],
                    "lease_token": None,
                    "lease_expires_at": None,
                    "dispatch_expires_at": None,
                    "blocked_reason": None,
                }
            ),
            execution_options={"synchronize_session": False},
        ),
    )
    return bool(result.rowcount)


__all__ = [
    "REFUSED_ATTEMPT_CAP",
    "REFUSED_DEADLINE",
    "REFUSED_LEASE_LIVE",
    "REFUSED_LEASE_SUPERSEDED",
    "REFUSED_MISSING",
    "REFUSED_NOT_CLAIMABLE",
    "REFUSED_TERMINAL",
    "ClaimResult",
    "Claimed",
    "Refused",
    "RunLeaseLost",
    "adopt_run",
    "cancel_run",
    "claim_run",
    "claimable_clause",
    "complete_run",
    "fail_run",
    "fenced_update",
    "force_fail_run",
    "refuse_claim",
    "requeue_run",
]
