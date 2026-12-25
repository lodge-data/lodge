"""Durable lifecycle for worker-backed project tenant moves.

A move is one transaction over every project-scoped and entity-child table in
the schema, so it can run for minutes with nothing to show for it. This module
is what makes it operable: admission (one live move per project), a claim, a
table-by-table progress signal, cooperative cancellation, and terminal state
that is fenced against a worker whose lease has already moved on.
"""

from __future__ import annotations

import uuid
from typing import Any, Callable

from sqlalchemy import text, update
from sqlmodel import Session, col, select

from backend.core.runtime import (
    FAILURE_ERROR,
    ClaimResult,
    adopt_run,
    cancel_run,
    claim_run,
    complete_run,
    fail_run,
    refuse_claim,
    report_progress,
)
from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.models.projects.tenant_reassignment_runs import (
    TENANT_REASSIGNMENT_STATUSES,
    ProjectTenantReassignmentRun,
)
from backend.models.tenants.tenants import Tenant
from backend.modules.projects.tenant_reassignment import ProjectReassignmentError
from backend.modules.projects.tenant_reassignment_run_kind import (
    TENANT_REASSIGNMENT_RUN_KIND,
)

ACTIVE_STATUSES = TENANT_REASSIGNMENT_STATUSES.active
TERMINAL_STATUSES = TENANT_REASSIGNMENT_STATUSES.terminal
CLAIMED_STATUSES = TENANT_REASSIGNMENT_STATUSES.claimed

#: Why a claim was refused, in the words an operator reads on the row.
BLOCKED_BEHIND_MOVE = "waiting: another move of this project is running"


class ProjectReassignmentCancelled(Exception):
    """Raised when an operator cancels a move between tables."""


def _lock_project_move(session: Session, project_id: uuid.UUID) -> None:
    """Take the one transaction-scoped lock that admits a move.

    Enqueue and claim must exclude each other, so they take the same lock
    under the same key: two call sites spelling the key out for themselves is
    how mutual exclusion stops being mutual without anything reporting it.
    """

    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {"lock_key": f"project-tenant-move:{project_id}"},
    )


def enqueue_tenant_reassignment_run(
    session: Session,
    *,
    project_id: uuid.UUID,
    target_tenant_id: uuid.UUID,
    actor_id: uuid.UUID | None,
) -> tuple[ProjectTenantReassignmentRun, bool]:
    """Create (or return) the one queued move for this project.

    Returns the run and whether this call created it, so a caller that already
    offered a run to the worker does not offer the same one again on every
    retry.

    Validation happens here rather than in the worker so an operator asking for
    an impossible move is told immediately, instead of watching a job fail.
    """

    project = session.get(Project, project_id)
    if project is None:
        raise ProjectReassignmentError(f"project {project_id} not found")
    tenant = session.get(Tenant, target_tenant_id)
    if tenant is None or tenant.deleted_at is not None:
        raise ProjectReassignmentError(f"tenant {target_tenant_id} not found")
    if project.tenant_id == target_tenant_id:
        raise ProjectReassignmentError("the project is already in that tenant")

    # Transaction-scoped: admission and the insert land together, so two
    # operators clicking Move at the same moment cannot both queue a run and
    # leave one of them to block on the other's row locks for an hour.
    _lock_project_move(session, project_id)
    existing = session.exec(
        select(ProjectTenantReassignmentRun)
        .where(
            col(ProjectTenantReassignmentRun.project_id) == project_id,
            col(ProjectTenantReassignmentRun.status).in_(ACTIVE_STATUSES),
        )
        .order_by(col(ProjectTenantReassignmentRun.created_at).desc())
        .with_for_update()
        .limit(1)
    ).first()
    if existing is not None:
        return existing, False

    now = utcnow()
    run = ProjectTenantReassignmentRun(
        # The run belongs to where the project is going: a system admin reads
        # it, and the target tenant is the one that gains the data.
        tenant_id=target_tenant_id,
        project_id=project_id,
        project_name=project.name,
        source_tenant_id=project.tenant_id,
        target_tenant_id=target_tenant_id,
        requested_by=actor_id,
        status="queued",
        stage="queued",
        # Stamped once and never rewritten: a reclaim does not buy a run more
        # wall clock, which is the point of an absolute ceiling.
        deadline_at=TENANT_REASSIGNMENT_RUN_KIND.deadline_from(now),
        last_dispatched_at=now,
        dispatch_expires_at=now + TENANT_REASSIGNMENT_RUN_KIND.dispatch_ttl,
        dispatch_count=1,
    )
    session.add(run)
    session.flush()
    return run, True


def latest_tenant_reassignment_run(
    session: Session, *, project_id: uuid.UUID
) -> ProjectTenantReassignmentRun | None:
    """The move a reader should be shown: the live one, else the last one."""

    return session.exec(
        select(ProjectTenantReassignmentRun)
        .where(col(ProjectTenantReassignmentRun.project_id) == project_id)
        .order_by(col(ProjectTenantReassignmentRun.created_at).desc())
        .limit(1)
    ).first()


def _admission_blocker(session: Session, run_id: uuid.UUID, project_id: uuid.UUID) -> str | None:
    """Whether another live move already owns this project.

    One move per project at a time. Two concurrent moves of the same project
    serialize on the same row locks anyway; the difference is that a refusal
    says so on the row instead of looking like a job that hung.
    """

    now = utcnow()
    _lock_project_move(session, project_id)
    live = session.exec(
        select(col(ProjectTenantReassignmentRun.id))
        .where(
            col(ProjectTenantReassignmentRun.id) != run_id,
            col(ProjectTenantReassignmentRun.project_id) == project_id,
            col(ProjectTenantReassignmentRun.status).in_(CLAIMED_STATUSES),
            col(ProjectTenantReassignmentRun.lease_expires_at) >= now,
        )
        .limit(1)
    ).first()
    return BLOCKED_BEHIND_MOVE if live is not None else None


def claim_tenant_reassignment_run(
    session: Session,
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID | None = None,
) -> ClaimResult:
    """Take ownership of a move, or say why this worker cannot.

    The caller commits: the advisory lock this takes is transaction scoped, so
    admission and the claim land together or neither does.
    """

    run = session.get(ProjectTenantReassignmentRun, run_id)
    if run is None:
        return refuse_claim(
            session, TENANT_REASSIGNMENT_RUN_KIND, run_id, "the move record no longer exists"
        )
    blocker = _admission_blocker(session, run_id, run.project_id)
    if blocker is not None:
        return refuse_claim(session, TENANT_REASSIGNMENT_RUN_KIND, run_id, blocker)
    if lease_token is not None:
        return adopt_run(session, TENANT_REASSIGNMENT_RUN_KIND, run_id, lease_token)
    return claim_run(session, TENANT_REASSIGNMENT_RUN_KIND, run_id)


def start_tenant_reassignment_stage(
    session: Session,
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
) -> None:
    """Record that the claimed run has entered its first working stage."""

    session.execute(
        update(ProjectTenantReassignmentRun)
        .where(col(ProjectTenantReassignmentRun.id) == run_id)
        .where(col(ProjectTenantReassignmentRun.lease_token) == lease_token)
        .values(stage="planning", started_at=utcnow()),
        execution_options={"synchronize_session": False},
    )


def assert_tenant_reassignment_not_cancelled(session: Session, *, run_id: uuid.UUID) -> None:
    """Raise if an operator asked this move to stop.

    Read separately from the progress write on purpose: folding a cancel probe
    into a telemetry write means a swallowed telemetry failure silently drops
    the cancellation with it.
    """

    state = session.exec(
        select(
            col(ProjectTenantReassignmentRun.status),
            col(ProjectTenantReassignmentRun.cancel_requested_at),
        ).where(col(ProjectTenantReassignmentRun.id) == run_id)
    ).first()
    if state is None:
        raise ProjectReassignmentCancelled(f"move {run_id} no longer exists")
    status, cancel_requested_at = state
    if status not in CLAIMED_STATUSES:
        raise ProjectReassignmentCancelled(f"move {run_id} is no longer active")
    if cancel_requested_at is not None:
        raise ProjectReassignmentCancelled(f"move {run_id} was cancelled by an operator")


def record_tenant_reassignment_progress(
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    table: str,
    done: int,
    total: int,
    session_factory: Callable[[], Any],
) -> None:
    """Publish the table a move has reached, from a short side transaction.

    Fenced: a worker whose lease has moved on learns it here, at the next
    table, rather than continuing to re-stamp rows for a run somebody else
    owns.
    """

    report_progress(
        TENANT_REASSIGNMENT_RUN_KIND,
        run_id,
        lease_token=lease_token,
        done=done,
        total=total,
        stage=table,
        session_factory=session_factory,
    )


def complete_tenant_reassignment_run(
    session: Session,
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    counts: dict[str, int],
    tables_total: int,
) -> None:
    """Record success, fenced, in the caller's transaction.

    Deliberately not a side session: it commits with the re-stamped rows it
    reports, so there is no window in which the project has moved and the run
    still reads ``running``.
    """

    complete_run(
        session,
        TENANT_REASSIGNMENT_RUN_KIND,
        run_id,
        lease_token=lease_token,
        status="completed",
        values={
            "stage": "completed",
            "counts": counts,
            "work_units_done": tables_total,
            "work_units_total": tables_total,
        },
    )


def fail_tenant_reassignment_run(
    session: Session,
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    message: str,
    failure_kind: str = FAILURE_ERROR,
) -> None:
    fail_run(
        session,
        TENANT_REASSIGNMENT_RUN_KIND,
        run_id,
        lease_token=lease_token,
        error=message,
        failure_kind=failure_kind,
        values={"stage": "failed"},
    )


def cancel_tenant_reassignment_run(
    session: Session,
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
) -> None:
    cancel_run(
        session,
        TENANT_REASSIGNMENT_RUN_KIND,
        run_id,
        lease_token=lease_token,
        status="cancelled",
        values={"stage": "cancelled"},
    )


def request_tenant_reassignment_cancellation(
    session: Session,
    *,
    run: ProjectTenantReassignmentRun,
    actor_id: uuid.UUID | None,
) -> ProjectTenantReassignmentRun:
    """Ask a live move to stop; cancel a queued one outright.

    A running move notices between tables and rolls back, so cancelling never
    leaves a project half-moved.

    Both writes are conditional statements rather than ORM assignments, because
    the caller's instance can be stale: a run claimed through the lifecycle's
    fenced UPDATEs still reads ``queued`` on an instance loaded before the
    claim, and terminalizing a claimed run on that reading would publish
    ``cancelled`` while its worker is still writing the move.
    """

    now = utcnow()
    session.execute(
        update(ProjectTenantReassignmentRun)
        .where(col(ProjectTenantReassignmentRun.id) == run.id)
        .where(col(ProjectTenantReassignmentRun.status).in_(ACTIVE_STATUSES))
        .where(col(ProjectTenantReassignmentRun.cancel_requested_at).is_(None))
        .values(cancel_requested_at=now, cancel_requested_by=actor_id),
        execution_options={"synchronize_session": False},
    )
    # Nobody has claimed it, so nobody will notice the request: end it here.
    session.execute(
        update(ProjectTenantReassignmentRun)
        .where(col(ProjectTenantReassignmentRun.id) == run.id)
        .where(col(ProjectTenantReassignmentRun.status).in_(TENANT_REASSIGNMENT_STATUSES.queued))
        .where(col(ProjectTenantReassignmentRun.lease_token).is_(None))
        .values(
            status="cancelled",
            stage="cancelled",
            completed_at=now,
            lease_expires_at=None,
        ),
        execution_options={"synchronize_session": False},
    )
    session.flush()
    session.refresh(run)
    return run


def finalize_stale_tenant_reassignment_cancellations(session: Session) -> int:
    """Close out moves whose worker died after an operator asked them to stop.

    Subsystem policy, not lifecycle: the shared sweep refuses to re-dispatch a
    run with a pending cancellation, which is right -- restarting a move an
    operator stopped is not a recovery -- but that refusal is also why nothing
    ends it. Left alone the row keeps its lease and keeps the project's
    single-flight slot, so every later request returns the dead run and the
    project cannot be moved at all until the deadline force-fails it hours
    later, under the wrong reason.

    Bounded by ``reclaim_grace`` for the same reason the sweep is: a worker
    inside one long sequential scan is alive, and terminalizing the row under
    it would hand the slot to a second move while the first is still writing.
    """

    now = utcnow()
    lease_expires = col(ProjectTenantReassignmentRun.lease_expires_at)
    result = session.execute(
        update(ProjectTenantReassignmentRun)
        .where(col(ProjectTenantReassignmentRun.status).in_(CLAIMED_STATUSES))
        .where(col(ProjectTenantReassignmentRun.cancel_requested_at).is_not(None))
        .where(
            lease_expires.is_(None)
            | (lease_expires < now - TENANT_REASSIGNMENT_RUN_KIND.reclaim_grace)
        )
        .values(
            status="cancelled",
            stage="cancelled",
            completed_at=now,
            lease_token=None,
            lease_expires_at=None,
            blocked_reason=None,
        ),
        execution_options={"synchronize_session": False},
    )
    session.flush()
    return int(result.rowcount or 0)  # type: ignore[attr-defined]


__all__ = [
    "ACTIVE_STATUSES",
    "BLOCKED_BEHIND_MOVE",
    "CLAIMED_STATUSES",
    "TERMINAL_STATUSES",
    "ProjectReassignmentCancelled",
    "assert_tenant_reassignment_not_cancelled",
    "cancel_tenant_reassignment_run",
    "claim_tenant_reassignment_run",
    "complete_tenant_reassignment_run",
    "enqueue_tenant_reassignment_run",
    "fail_tenant_reassignment_run",
    "finalize_stale_tenant_reassignment_cancellations",
    "latest_tenant_reassignment_run",
    "record_tenant_reassignment_progress",
    "request_tenant_reassignment_cancellation",
    "start_tenant_reassignment_stage",
]
