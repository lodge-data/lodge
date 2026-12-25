"""Worker-backed project branch merge and delete execution."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import dramatiq

from backend.core.jobs.cancel_poll import CancelPoll

logger = logging.getLogger(__name__)


#: ProjectBranchMergeRun.stage is VARCHAR(64).
STAGE_COLUMN_LENGTH = 64


@contextmanager
def _project_branch_actor_scope(
    tenant_id: uuid.UUID,
    branch_id: uuid.UUID,
) -> Iterator[None]:
    """Bind both isolation contexts required by background branch work."""

    from backend.core.middleware.tenant_context import tenant_scope
    from backend.core.ontology.branch_scope import project_branch_scope

    with tenant_scope(tenant_id), project_branch_scope(branch_id):
        yield


@dramatiq.actor(
    # Served by the always-on compose branch-worker (VM_BRANCH_WORKER_QUEUES).
    queue_name="branch_runs",
    max_retries=0,
    time_limit=21_600_000,
    # Unexpected shutdowns hand the run back safely. Only durable batch
    # preparation advertises resumability to planned deployments below.
    notify_shutdown=True,
)
def run_project_branch_actor(run_id: str, lease_token: str | None = None) -> None:
    """Execute one branch merge or delete under a timer-renewed lease.

    Current dispatches carry only ``run_id`` and the actor claims execution.
    ``lease_token`` remains solely for messages published by the pre-upgrade
    recovery path during a rolling deploy; those messages adopt their named
    legacy lease and are refused once that lease is no longer current.
    """

    try:
        parsed_run_id = uuid.UUID(run_id)
        adopted_lease_token = uuid.UUID(lease_token) if lease_token else None
    except ValueError:
        logger.warning("Invalid project branch run_id=%r lease_token=%r", run_id, lease_token)
        return

    import backend.workers.runtime as runtime
    from backend.core.ops.drain_lease import hold_drain_lease
    from backend.core.runtime import (
        RunLeaseLost,
        interruption_handoff_recorder,
        report_progress,
        run_lease,
    )
    from backend.core.runtime.actor import guard_run
    from backend.core.runtime.sessions import progress_session
    from backend.models.project_branches import ProjectBranchMergeRun
    from backend.modules.project_branches.merge import (
        BranchRunCancelled,
        branch_commit_fence,
        claim_branch_run,
        complete_branch_run,
        execute_branch_run,
        fail_branch_run,
    )
    from backend.modules.project_branches.run_kind import (
        BRANCH_RUN_KIND,
        apply_branch_run_timeouts,
    )
    from backend.modules.project_branches.run_stage_timings import (
        CHECKPOINT_STAGE,
        PROGRESS_WRITE_STAGE,
        TAIL_STAGE,
        BranchRunStageTimer,
    )

    runtime.refresh_settings_overrides()

    with runtime.get_session() as lookup_session:
        pending = lookup_session.get(ProjectBranchMergeRun, parsed_run_id)
        if pending is None:
            logger.warning("project branch run %s no longer exists", parsed_run_id)
            return
        tenant_id = pending.tenant_id
        branch_id = pending.branch_id

    # Everything below runs inside the run's own branch scope, the claim
    # included. ``project_branch_merge_runs`` is a branch control table, and
    # the branch DML guard narrows every bulk write on it to the selected
    # branch: from Main the claim, the heartbeat and every progress write
    # would match zero rows, so a perfectly healthy run would declare its own
    # lease lost while recovery saw a run nobody was renewing.
    with _project_branch_actor_scope(tenant_id, branch_id):
        with runtime.get_session() as claim_session:
            run = claim_branch_run(
                claim_session,
                run_id=parsed_run_id,
                adopted_lease_token=adopted_lease_token,
            )
        if run is None:
            # Owned by somebody else, already terminal, or out of attempts.
            # No redispatch from here: recovery is the single thing that
            # decides when a run is offered again, which is what stops one
            # queued run from emitting a duplicate message every minute for
            # the rest of its life.
            logger.info("project branch run %s was not claimable", parsed_run_id)
            return
        lease_token_value = run.lease_token
        if lease_token_value is None:
            logger.error("project branch run %s was claimed without a lease", parsed_run_id)
            return
        # Cumulative across attempts: a reclaimed run keeps what earlier
        # attempts spent, because that time is part of why the run is slow.
        prior = run.progress if isinstance(getattr(run, "progress", None), dict) else {}
        timer = BranchRunStageTimer(
            prior.get("stage_timings"),
            records=int(getattr(run, "work_units_done", 0) or 0),
        )
        plan = {"completed": prior.get("completed", 0), "total": prior.get("total", 0)}

        def progress_values() -> dict[str, object]:
            return {"progress": {**plan, "stage_timings": timer.snapshot()}}

        def publish_progress(stage: str, completed: int, total: int, records: int) -> None:
            # ``records`` is what the lifecycle watches: it counts work that
            # actually happened, so a loop republishing the same stage plan
            # cannot make a wedged run look busy. ``progress`` stays the
            # coarse plan the progress bar draws. Stage timings ride on the
            # same write, so they cost no extra round trip.
            timer.publish(stage, records)
            plan.update(completed=completed, total=total)
            with timer.section(PROGRESS_WRITE_STAGE):
                report_progress(
                    BRANCH_RUN_KIND,
                    parsed_run_id,
                    lease_token=lease_token_value,
                    done=records,
                    # The column is a short label (VARCHAR(64)); the full name
                    # is kept in stage_timings. A layered flip names its steps by
                    # table and column, which can exceed it, and the resulting
                    # truncation error failed a production merge.
                    stage=stage[:STAGE_COLUMN_LENGTH],
                    values=progress_values(),
                    # The worker pool, not the heartbeat one: a merge publishes
                    # progress per batch, and the heartbeat engine holds a single
                    # connection so that a beat never queues behind work.
                    session_factory=progress_session,
                )

        def publish_tail_timings() -> None:
            # A failed or cancelled run never reaches ``complete_branch_run``;
            # its unwind is often where the hours went. Written only after the
            # work session has closed, so it cannot wait on that session's
            # locks on this row.
            timer.publish(TAIL_STAGE, 0)
            try:
                report_progress(
                    BRANCH_RUN_KIND,
                    parsed_run_id,
                    lease_token=lease_token_value,
                    values=progress_values(),
                    session_factory=progress_session,
                )
            except Exception:  # noqa: BLE001 - telemetry must not mask the failure
                logger.debug("project branch run %s timings were not saved", parsed_run_id)

        def read_cancelled() -> bool:
            with progress_session() as cancel_session:
                current = cancel_session.get(ProjectBranchMergeRun, parsed_run_id)
                return current is None or current.cancel_requested

        cancel_poll = CancelPoll(read_cancelled)

        def checkpoint() -> None:
            # Three reasons to stop, one call. ``lease.check`` raises when
            # another worker has taken this run, and when the declared
            # deadline has passed while this worker can still unwind on its
            # own terms. It is in-memory; the cancel flag is a database read,
            # so it is polled at most every CANCEL_POLL_SECONDS.
            with timer.section(CHECKPOINT_STAGE):
                lease.check()
                cancelled = cancel_poll()
            if cancelled:
                raise BranchRunCancelled(f"branch run {parsed_run_id} was cancelled")

        def terminalize(message: str, failure_kind: str | None = None) -> None:
            try:
                lease.prepare_terminalization()
                with (
                    runtime.get_session() as failure_session,
                    timer.measuring(failure_session.get_bind()),
                ):
                    failing = failure_session.get(ProjectBranchMergeRun, parsed_run_id)
                    if failing is None:
                        return
                    extra = {"failure_kind": failure_kind} if failure_kind else {}
                    fail_branch_run(
                        failure_session,
                        run=failing,
                        lease_token=lease_token_value,
                        message=message,
                        # A layered merge hands its branch back here, batch by
                        # batch; its restore steps get stage timings too.
                        publish_progress=publish_progress,
                        **extra,
                    )
            except RunLeaseLost:
                # Another worker owns this run now, or recovery already failed
                # it for exceeding its deadline. Either way the row is not
                # ours to write and the reason on it is more current.
                logger.warning(
                    "project branch run %s could not be terminalized: the lease is gone",
                    parsed_run_id,
                )

        def record_failure(
            *,
            run_id: uuid.UUID,
            lease_token: uuid.UUID,
            message: str,
            failure_kind: str | None = None,
        ) -> None:
            terminalize(message, failure_kind)

        def work() -> None:
            try:
                with runtime.get_session() as session, timer.measuring(session.get_bind()):
                    apply_branch_run_timeouts(session)
                    active = session.get(ProjectBranchMergeRun, parsed_run_id)
                    if active is None:
                        raise ValueError("project branch run no longer exists")
                    report = execute_branch_run(
                        session,
                        run=active,
                        publish_progress=publish_progress,
                        checkpoint=checkpoint,
                        commit_fence=branch_commit_fence(parsed_run_id, lease_token_value),
                    )
                    timer.publish(TAIL_STAGE, 0)
                    lease.prepare_terminalization()
                    complete_branch_run(
                        session,
                        run=active,
                        lease_token=lease_token_value,
                        report=report,
                        progress={**plan, "stage_timings": timer.snapshot()},
                    )
                    if active.action == "merge":
                        # A merge can retire members or advance which rows
                        # Main folds, so its cached property-facet summary is
                        # stale; mark it dirty rather than recompute inline
                        # (see facet_summary.py -- stale rows still serve,
                        # with as_of, while a resweep catches up).
                        from backend.modules.ontology.property_values.facet_summary import (
                            mark_project_facet_summary_dirty,
                        )

                        mark_project_facet_summary_dirty(session, active.project_id)
                        session.commit()
            except BaseException:
                publish_tail_timings()
                raise

        # The lease is held around the guard, not inside it, because
        # ``checkpoint`` closes over the handle and because a lease that drops
        # while unwinding must not be mistaken for the work's own failure.
        with (
            hold_drain_lease(
                "project-branch",
                label=f"run={parsed_run_id}",
                # An atomic copy/promotion is restartable, not resumable: a
                # handoff rolls back its unfinished transaction. Advertising
                # it as resumable can replay hours of work on every deploy.
                resumable=run.action in {"stage", "unstage"},
            ),
            run_lease(BRANCH_RUN_KIND, parsed_run_id, lease_token=lease_token_value) as lease,
        ):
            guard_run(
                run_id=parsed_run_id,
                lease_token=lease_token_value,
                label="project branch run",
                work=work,
                record_failure=record_failure,
                # Staging keeps completed batches, promotion is one
                # transaction and cleanup after it is phase-aware, so the
                # next claim resumes rather than replays.
                record_interruption=interruption_handoff_recorder(
                    runtime.get_session, BRANCH_RUN_KIND, label="project branch run"
                ),
                cancelled_exception=BranchRunCancelled,
                on_cancelled=lambda exc: terminalize(str(exc)),
                # A merge dying mid-flight is worth a traceback in the worker
                # log, and the row already carries the reason by then.
                reraise_deadline=True,
                reraise_lease_lost=True,
            )


__all__ = ["run_project_branch_actor"]
