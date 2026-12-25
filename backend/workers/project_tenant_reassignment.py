"""Worker for moving one project, and all of its data, to another tenant.

The actor is the shared lifecycle's four-step shape: claim, commit, work under
a timer-renewed lease, terminalize fenced. The work itself is one transaction
over every project-scoped and entity-child table in the schema, so the table it
has reached is published between statements: that is the only thing an operator
can see while a move sequentially scans a table with no index on ``project_id``.
"""

from __future__ import annotations

import logging
import uuid
from typing import TYPE_CHECKING

import dramatiq

from backend.modules.projects.tenant_reassignment_run_kind import (
    TENANT_REASSIGNMENT_RUN_KIND,
)

if TYPE_CHECKING:
    # Type-only: the worker keeps its heavy imports inside the actor so a
    # dramatiq process pays for them once it has work, not at module load.
    from backend.core.runtime import RunLeaseHandle

logger = logging.getLogger(__name__)


def _parse_optional_uuid(value: str | None) -> uuid.UUID | None:
    if not value:
        return None
    return uuid.UUID(value)


@dramatiq.actor(
    queue_name="background",
    max_retries=0,
    time_limit=TENANT_REASSIGNMENT_RUN_KIND.actor_time_limit_ms(),
    notify_shutdown=True,
)
def run_project_tenant_reassignment_actor(
    run_id: str,
    lease_token: str | None = None,
) -> None:
    """Execute one durable project tenant move outside the request."""

    try:
        parsed_run_id = uuid.UUID(run_id)
    except ValueError:
        logger.warning("Invalid project tenant move run_id=%r", run_id)
        return

    import backend.workers.runtime as runtime
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.core.ontology.branch_scope import selected_branch_scope

    runtime.refresh_settings_overrides()

    try:
        parsed_lease_token = _parse_optional_uuid(lease_token)
    except ValueError:
        logger.warning("Invalid move lease_token=%r for run %s", lease_token, parsed_run_id)
        return

    # Main, explicitly. ProjectBranchContextMiddleware stamps the enqueueing
    # request's branch into every message and pins it before this actor runs,
    # so a system admin who happened to have a branch checked out when they
    # clicked Move would otherwise run the whole move inside that branch:
    # ``session.get(Project, ...)`` would resolve the branch's working copy and
    # the re-parented row would be the copy, not the project. A move belongs to
    # the project across every branch, so it clears the ambient scope rather
    # than inheriting one. The tenant scope is cleared for the same reason:
    # the message carries the requester's tenant, and row security lets a
    # tenant-scoped caller write only its own tenant's rows, so the re-stamp
    # to the target tenant must run as system work.
    with selected_branch_scope(None), tenant_scope(None):
        _run_claimed_move(parsed_run_id, parsed_lease_token)


def _run_claimed_move(parsed_run_id: uuid.UUID, parsed_lease_token: uuid.UUID | None) -> None:
    """Claim one move and execute it, on Main, under a renewed lease."""

    import backend.workers.runtime as runtime
    from backend.core.runtime import Refused, run_lease
    from backend.core.runtime.actor import guard_run
    from backend.modules.projects.tenant_reassignment_runs import (
        ProjectReassignmentCancelled,
        cancel_tenant_reassignment_run,
        claim_tenant_reassignment_run,
        start_tenant_reassignment_stage,
    )

    with runtime.get_session() as session:
        claim = claim_tenant_reassignment_run(
            session,
            run_id=parsed_run_id,
            lease_token=parsed_lease_token,
        )
        if isinstance(claim, Refused):
            # Committed so the refusal reason is durable: a move waiting
            # behind another move says so on its own row instead of sitting at
            # queued, indistinguishable from a lost queue message.
            session.commit()
            logger.info("project tenant move %s not claimed: %s", parsed_run_id, claim.reason)
            return
        start_tenant_reassignment_stage(
            session, run_id=parsed_run_id, lease_token=claim.lease_token
        )
        session.commit()

    token = claim.lease_token

    def work() -> None:
        # The lease is renewed by a timer from here, on its own connection,
        # whether or not the move reports anything: a worker alive inside one
        # 19 GB sequential scan must not starve its own lease and get a second
        # worker dispatched onto the same rows.
        with run_lease(TENANT_REASSIGNMENT_RUN_KIND, parsed_run_id, lease_token=token) as lease:
            execute_tenant_reassignment(run_id=parsed_run_id, lease=lease, lease_token=token)

    def on_cancelled(exc: BaseException) -> None:
        with runtime.get_session() as session:
            cancel_tenant_reassignment_run(session, run_id=parsed_run_id, lease_token=token)
            session.commit()

    guard_run(
        run_id=parsed_run_id,
        lease_token=token,
        label="project tenant move",
        work=work,
        record_failure=_record_failure,
        cancelled_exception=ProjectReassignmentCancelled,
        on_cancelled=on_cancelled,
    )


def execute_tenant_reassignment(
    *,
    run_id: uuid.UUID,
    lease: RunLeaseHandle,
    lease_token: uuid.UUID,
) -> None:
    """Run one claimed move under bounded statements, reporting every table.

    Still one transaction, so a project either moves whole or not at all. Each
    table is a checkpoint where the lease, the deadline and the operator's
    cancellation are all checked, and where the run publishes where it is.
    """

    import backend.workers.runtime as runtime
    from backend.core.runtime import bounded_session
    from backend.core.runtime.sessions import progress_session
    from backend.models.projects.tenant_reassignment_runs import ProjectTenantReassignmentRun
    from backend.modules.projects.tenant_reassignment import (
        plan_project_reassignment,
        reassign_project_tenant,
    )
    from backend.modules.projects.tenant_reassignment_runs import (
        assert_tenant_reassignment_not_cancelled,
        complete_tenant_reassignment_run,
        record_tenant_reassignment_progress,
    )

    with bounded_session(
        TENANT_REASSIGNMENT_RUN_KIND, session_factory=runtime.get_session
    ) as session:
        run = session.get(ProjectTenantReassignmentRun, run_id)
        if run is None:
            raise ValueError("The move record no longer exists")
        project_id = run.project_id
        target_tenant_id = run.target_tenant_id

        # Planned once, here, and handed to the move: the total a run declares
        # and the tables it re-stamps must be one read of the catalog, or
        # concurrent DDL makes the progress bar lie.
        plan = plan_project_reassignment(session, project_id)
        tables_total = len(plan) + 1
        record_tenant_reassignment_progress(
            run_id=run_id,
            lease_token=lease_token,
            table="planning",
            done=0,
            total=tables_total,
            session_factory=progress_session,
        )

        def progress(table: str, done: int, total: int) -> None:
            lease.check()
            assert_tenant_reassignment_not_cancelled(session, run_id=run_id)
            record_tenant_reassignment_progress(
                run_id=run_id,
                lease_token=lease_token,
                table=table,
                done=done,
                total=total,
                # The reserved progress pool: the work session above holds the
                # worker pool's connection for the whole move, so a second
                # checkout there would wait and fail.
                session_factory=progress_session,
            )

        counts = reassign_project_tenant(
            session,
            project_id=project_id,
            target_tenant_id=target_tenant_id,
            plan=plan,
            progress=progress,
        )
        lease.check()
        lease.prepare_terminalization()
        complete_tenant_reassignment_run(
            session,
            run_id=run_id,
            lease_token=lease_token,
            counts=counts,
            tables_total=tables_total,
        )
        session.commit()


def _record_failure(
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    message: str,
    failure_kind: str | None = None,
) -> None:
    """Record why this run ended, on a session of its own.

    The work session is rolled back by the time we get here, so the reason
    needs a fresh one. Its own try/except because a move that dies and then
    cannot say why is the exact state this job exists to eliminate.
    """

    import backend.workers.runtime as runtime
    from backend.core.runtime import FAILURE_ERROR, RunLeaseLost
    from backend.modules.projects.tenant_reassignment_runs import fail_tenant_reassignment_run

    try:
        with runtime.get_session() as session:
            fail_tenant_reassignment_run(
                session,
                run_id=run_id,
                lease_token=lease_token,
                message=message,
                failure_kind=failure_kind or FAILURE_ERROR,
            )
            session.commit()
    except RunLeaseLost:
        logger.warning(
            "project tenant move %s could not record its failure: the lease moved on", run_id
        )
    except Exception:  # noqa: BLE001
        logger.exception("project tenant move %s could not record terminal state", run_id)


def enqueue_project_tenant_reassignment_run(run_id: str) -> None:
    """Offer one queued move to the worker."""

    run_project_tenant_reassignment_actor.send(run_id)


__all__ = [
    "enqueue_project_tenant_reassignment_run",
    "execute_tenant_reassignment",
    "run_project_tenant_reassignment_actor",
]
