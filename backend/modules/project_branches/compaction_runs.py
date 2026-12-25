"""Durable lifecycle for Main compaction runs, and the scheduler tick that queues them.

One compaction run is live at a time for the whole database: the I/O budget is
the database's, not a project's. The tick queues the next slice for the
oldest member that is not paused; a run compacts its member until done, its
deadline, or a table that stays locked, and the cursors carry the position to
the next run.
"""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta

from sqlalchemy import text, update
from sqlmodel import Session, col, select

from backend.core.runtime import cancel_run, claim_run, complete_run, fail_run, refuse_claim
from backend.core.runtime.lease import ClaimResult
from backend.models.base import utcnow
from backend.models.project_main_members import (
    COMPACTION_RUN_STATUSES,
    ProjectMainCompactionRun,
    ProjectMainMember,
)
from backend.modules.project_branches.compaction_run_kind import COMPACTION_RUN_KIND

logger = logging.getLogger(__name__)

ACTIVE_STATUSES = COMPACTION_RUN_STATUSES.active
CLAIMED_STATUSES = COMPACTION_RUN_STATUSES.claimed
PAUSED = "paused"
BLOCKED_BEHIND_RUN = "waiting: another Main compaction run is live"
_ADMISSION_LOCK = "project-main-compaction"
#: A member whose last run failed waits this long before the tick retries it.
FAILURE_BACKOFF = timedelta(minutes=15)


class CompactionCancelled(Exception):
    """An operator asked the run to stop; the cursors keep its position."""


def _lock_admission(session: Session) -> None:
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": _ADMISSION_LOCK}
    )


def enqueue_next_compaction(session: Session) -> ProjectMainCompactionRun | None:
    """Queue a run for the oldest member that needs one, unless a run is live.

    A member whose latest run paused on a unique-key violation is skipped
    until an operator queues it with :func:`enqueue_compaction_run`; one whose
    last run failed waits ``FAILURE_BACKOFF``.
    """

    _lock_admission(session)
    live = session.exec(
        select(col(ProjectMainCompactionRun.id))
        .where(col(ProjectMainCompactionRun.status).in_(ACTIVE_STATUSES))
        .limit(1)
    ).first()
    if live is not None:
        return None
    member = session.execute(
        text(
            """
            SELECT member.branch_id FROM project_main_members member
            LEFT JOIN LATERAL (
                SELECT run.status, run.completed_at FROM project_main_compaction_runs run
                WHERE run.branch_id = member.branch_id
                ORDER BY run.created_at DESC LIMIT 1
            ) latest ON TRUE
            WHERE member.state = 'member'
              AND latest.status IS DISTINCT FROM :paused
              AND (latest.status = 'failed' AND latest.completed_at > now() - :backoff) IS NOT TRUE
            ORDER BY member.joined_at, member.branch_id
            LIMIT 1
            """
        ),
        {"paused": PAUSED, "backoff": FAILURE_BACKOFF},
    ).scalar_one_or_none()
    if member is None:
        return None
    return enqueue_compaction_run(session, branch_id=member, admitted=True)


def enqueue_compaction_run(
    session: Session, *, branch_id: uuid.UUID, admitted: bool = False
) -> ProjectMainCompactionRun:
    """Queue a run for one member; returns the live run when one exists for it."""

    if not admitted:
        _lock_admission(session)
    existing = session.exec(
        select(ProjectMainCompactionRun).where(
            col(ProjectMainCompactionRun.branch_id) == branch_id,
            col(ProjectMainCompactionRun.status).in_(ACTIVE_STATUSES),
        )
    ).first()
    if existing is not None:
        return existing
    member = session.get(ProjectMainMember, branch_id)
    if member is None or member.state != "member":
        raise ValueError(f"branch {branch_id} is not an active Main member")
    now = utcnow()
    run = ProjectMainCompactionRun(
        tenant_id=member.tenant_id,
        branch_id=branch_id,
        project_id=member.project_id,
        deadline_at=COMPACTION_RUN_KIND.deadline_from(now),
        last_dispatched_at=now,
        dispatch_expires_at=now + COMPACTION_RUN_KIND.dispatch_ttl,
        dispatch_count=1,
    )
    session.add(run)
    session.flush()
    return run


def claim_compaction_run(session: Session, *, run_id: uuid.UUID) -> ClaimResult:
    """Claim a queued run unless another run holds a live lease. The caller commits."""

    _lock_admission(session)
    live = session.exec(
        select(col(ProjectMainCompactionRun.id)).where(
            col(ProjectMainCompactionRun.id) != run_id,
            col(ProjectMainCompactionRun.status).in_(CLAIMED_STATUSES),
            col(ProjectMainCompactionRun.lease_expires_at) >= utcnow(),
        )
    ).first()
    if live is not None:
        return refuse_claim(session, COMPACTION_RUN_KIND, run_id, BLOCKED_BEHIND_RUN)
    return claim_run(session, COMPACTION_RUN_KIND, run_id)


def start_compaction_run(session: Session, *, run_id: uuid.UUID, lease_token: uuid.UUID) -> None:
    session.execute(
        update(ProjectMainCompactionRun)
        .where(col(ProjectMainCompactionRun.id) == run_id)
        .where(col(ProjectMainCompactionRun.lease_token) == lease_token)
        .values(stage="planning", started_at=utcnow()),
        execution_options={"synchronize_session": False},
    )


def complete_compaction_run(
    session: Session, *, run_id: uuid.UUID, lease_token: uuid.UUID, outcome: str, progress: dict
) -> None:
    complete_run(
        session,
        COMPACTION_RUN_KIND,
        run_id,
        lease_token=lease_token,
        status="completed",
        values={"stage": outcome, "progress": progress},
    )


def fail_compaction_run(
    session: Session,
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    message: str,
    failure_kind: str,
    status: str | None = None,
) -> None:
    fail_run(
        session,
        COMPACTION_RUN_KIND,
        run_id,
        lease_token=lease_token,
        error=message,
        failure_kind=failure_kind,
        status=status,
        values={"stage": status or "failed"},
    )


def cancel_compaction_run(session: Session, *, run_id: uuid.UUID, lease_token: uuid.UUID) -> None:
    cancel_run(
        session,
        COMPACTION_RUN_KIND,
        run_id,
        lease_token=lease_token,
        status="cancelled",
        values={"stage": "cancelled"},
    )


def request_compaction_cancel(session: Session, *, run_id: uuid.UUID) -> None:
    """Ask a live run to stop at its next batch; cancel a queued one outright.

    Stopping loses nothing: every batch committed its relabel and cursor, and
    a later run resumes from there.
    """

    now = utcnow()
    session.execute(
        update(ProjectMainCompactionRun)
        .where(col(ProjectMainCompactionRun.id) == run_id)
        .where(col(ProjectMainCompactionRun.status).in_(ACTIVE_STATUSES))
        .where(col(ProjectMainCompactionRun.cancel_requested_at).is_(None))
        .values(cancel_requested_at=now),
        execution_options={"synchronize_session": False},
    )
    session.execute(
        update(ProjectMainCompactionRun)
        .where(col(ProjectMainCompactionRun.id) == run_id)
        .where(col(ProjectMainCompactionRun.status).in_(COMPACTION_RUN_STATUSES.queued))
        .where(col(ProjectMainCompactionRun.lease_token).is_(None))
        .values(status="cancelled", stage="cancelled", completed_at=now),
        execution_options={"synchronize_session": False},
    )


def finalize_stale_compaction_cancellations(session: Session) -> int:
    """End cancelled runs whose worker died, so the single-flight slot frees."""

    now = utcnow()
    expires = col(ProjectMainCompactionRun.lease_expires_at)
    result = session.execute(
        update(ProjectMainCompactionRun)
        .where(col(ProjectMainCompactionRun.status).in_(CLAIMED_STATUSES))
        .where(col(ProjectMainCompactionRun.cancel_requested_at).is_not(None))
        .where(expires.is_(None) | (expires < now - COMPACTION_RUN_KIND.reclaim_grace))
        .values(
            status="cancelled",
            stage="cancelled",
            completed_at=now,
            lease_token=None,
            lease_expires_at=None,
        ),
        execution_options={"synchronize_session": False},
    )
    return int(getattr(result, "rowcount", 0) or 0)


__all__ = [
    "BLOCKED_BEHIND_RUN",
    "CompactionCancelled",
    "PAUSED",
    "cancel_compaction_run",
    "claim_compaction_run",
    "complete_compaction_run",
    "enqueue_compaction_run",
    "enqueue_next_compaction",
    "fail_compaction_run",
    "finalize_stale_compaction_cancellations",
    "request_compaction_cancel",
    "start_compaction_run",
]
