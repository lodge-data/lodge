"""Worker for Main compaction: fold one merged member's rows into base.

The shared lifecycle's shape: claim (one live run in the database), work under
a timer-renewed lease on Main, terminalize fenced. The work commits every
batch, so a cancel, a lost lease or a crash loses at most one batch, and the
next run resumes from the cursors.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import TYPE_CHECKING, Any

import dramatiq

from backend.modules.project_branches.compaction_run_kind import COMPACTION_RUN_KIND

if TYPE_CHECKING:
    from backend.core.runtime import RunLeaseHandle
    from backend.modules.project_branches.compaction import CompactionProgress
    from backend.modules.project_branches.compaction_pacing import (
        CompactionPacer,
        PressureReading,
    )

logger = logging.getLogger(__name__)

#: Longest a run goes without writing its progress while in one stage.
PROGRESS_SECONDS = 5.0


@dramatiq.actor(
    queue_name="background",
    max_retries=0,
    time_limit=COMPACTION_RUN_KIND.actor_time_limit_ms(),
    notify_shutdown=True,
)
def run_main_compaction_actor(run_id: str) -> None:
    """Execute one Main compaction run. Always on Main, never in a branch scope."""

    try:
        parsed_run_id = uuid.UUID(run_id)
    except ValueError:
        logger.warning("Invalid Main compaction run_id=%r", run_id)
        return

    import backend.workers.runtime as runtime
    from backend.core.ontology.branch_scope import selected_branch_scope

    runtime.refresh_settings_overrides()
    # Main, explicitly: the broker middleware would otherwise pin whatever
    # branch the enqueueing context had selected.
    with selected_branch_scope(None):
        _run_claimed(parsed_run_id)


def _run_claimed(run_id: uuid.UUID) -> None:
    import backend.workers.runtime as runtime
    from backend.core.runtime import Refused, interruption_handoff_recorder, run_lease
    from backend.core.runtime.actor import guard_run
    from backend.modules.project_branches.compaction_runs import (
        CompactionCancelled,
        cancel_compaction_run,
        claim_compaction_run,
        start_compaction_run,
    )

    with runtime.get_session() as session:
        claim = claim_compaction_run(session, run_id=run_id)
        if isinstance(claim, Refused):
            session.commit()
            logger.info("Main compaction run %s not claimed: %s", run_id, claim.reason)
            return
        start_compaction_run(session, run_id=run_id, lease_token=claim.lease_token)
        session.commit()
    token = claim.lease_token

    def work() -> None:
        with run_lease(COMPACTION_RUN_KIND, run_id, lease_token=token) as lease:
            execute_compaction_run(run_id=run_id, lease=lease, lease_token=token)

    def on_cancelled(exc: BaseException) -> None:
        with runtime.get_session() as session:
            cancel_compaction_run(session, run_id=run_id, lease_token=token)
            session.commit()

    guard_run(
        run_id=run_id,
        lease_token=token,
        label="Main compaction run",
        work=work,
        record_failure=_record_failure,
        # Every batch is durable, so an interrupted run resumes, not replays.
        record_interruption=interruption_handoff_recorder(
            runtime.get_session, COMPACTION_RUN_KIND, label="Main compaction run"
        ),
        cancelled_exception=CompactionCancelled,
        on_cancelled=on_cancelled,
    )


def execute_compaction_run(
    *,
    run_id: uuid.UUID,
    lease: RunLeaseHandle,
    lease_token: uuid.UUID,
    session_factory: Callable[[], AbstractContextManager[Any]] | None = None,
    progress_factory: Callable[[], AbstractContextManager[Any]] | None = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    read_pressure: Callable[[], PressureReading | None] | None = None,
) -> str:
    """Compact the run's member under the lease. Returns the outcome stage.

    ``read_pressure`` replaces the database pressure query (tests).
    """

    from sqlalchemy import func

    import backend.workers.runtime as runtime
    from backend.config import settings
    from backend.core.jobs.cancel_poll import CancelPoll
    from backend.core.runtime import apply_run_timeouts, lock_run_for_commit, report_progress
    from backend.core.runtime.sessions import progress_session
    from backend.models.project_main_members import ProjectMainCompactionRun
    from backend.modules.project_branches.compaction import (
        CompactionHooks,
        CompactionSettings,
        CompactionUniqueViolation,
    )
    from backend.modules.project_branches.compaction_member import compact_member
    from backend.modules.project_branches.compaction_pacing import (
        CompactionPacer,
        PacingPolicy,
        PressureSampler,
    )
    from backend.modules.project_branches.compaction_runs import (
        CompactionCancelled,
        complete_compaction_run,
    )
    from backend.modules.project_branches.merged_history import UnpromotedHistory
    from backend.modules.project_branches.run_stage_timings import BranchRunStageTimer

    work_sessions = session_factory or runtime.get_session
    side_sessions = progress_factory or progress_session
    # The pressure query runs on the side pool, never inside the work session.
    pacer = CompactionPacer(
        PacingPolicy.from_settings(settings),
        read_pressure or PressureSampler(side_sessions, clock=clock),
        clock=clock,
        sleep=sleep,
    )
    compaction_settings = CompactionSettings(
        io_per_index_entry=settings.main_compaction_io_per_index_entry,
    )

    def read_cancelled() -> bool:
        with side_sessions() as side:
            current = side.get(ProjectMainCompactionRun, run_id)
            return current is None or current.cancel_requested_at is not None

    cancel_poll = CancelPoll(read_cancelled)

    def checkpoint() -> None:
        lease.check()
        if cancel_poll():
            raise CompactionCancelled(f"Main compaction run {run_id} was cancelled")

    with work_sessions() as session:
        apply_run_timeouts(session, COMPACTION_RUN_KIND)
        run = session.get(ProjectMainCompactionRun, run_id)
        if run is None:
            raise ValueError("the compaction run no longer exists")
        branch_id = run.branch_id
        prior = run.progress if isinstance(run.progress, dict) else {}
        timer = BranchRunStageTimer(
            prior.get("stage_timings"), records=int(run.work_units_done or 0)
        )

        reported: dict[str, Any] = {"stage": None, "at": 0.0}

        def publish(stage: str, progress: CompactionProgress) -> None:
            timer.publish(stage, progress.relabelled)
            # A progress write per batch is one more commit (and fsync) per
            # batch: write on a stage change and at most every few seconds.
            # The terminal write below always carries the final state.
            now = clock()
            if stage == reported["stage"] and now - reported["at"] < PROGRESS_SECONDS:
                return
            reported.update(stage=stage, at=now)
            report_progress(
                COMPACTION_RUN_KIND,
                run_id,
                lease_token=lease_token,
                done=progress.relabelled,
                total=progress.relabelled + progress.remaining,
                stage=stage,
                values={
                    "progress": _progress_json(progress, pacer, timer),
                    # First write wins: work_units_done is cumulative for the
                    # member (seeded from the cursors at "planned", the first
                    # stage of every attempt), so this pins what it read as
                    # THIS run's starting point. COALESCE makes it a no-op on
                    # every publish after the first, and on every attempt
                    # after this run's first live one, so a reclaimed run's
                    # earlier attempts are not forgotten -- see
                    # deadline_breach_outcome.
                    "work_units_done_at_start": func.coalesce(
                        ProjectMainCompactionRun.work_units_done_at_start,
                        progress.relabelled,
                    ),
                },
                session_factory=side_sessions,
            )

        hooks = CompactionHooks(
            checkpoint=checkpoint,
            publish=publish,
            commit_fence=lambda work: lock_run_for_commit(
                work, COMPACTION_RUN_KIND, run_id, lease_token
            ),
            pacer=pacer,
            sleep=sleep,
        )
        session.commit()
        try:
            with timer.measuring(session.get_bind()):
                outcome, progress = compact_member(session, branch_id, compaction_settings, hooks)
        except CompactionUniqueViolation as violation:
            session.rollback()
            _pause(
                session,
                run_id,
                lease_token,
                branch_id,
                message=f"paused: relabel would duplicate a Main natural key (I2): {violation}",
                title="Main compaction paused on a duplicate key",
                detail=(
                    f"Compacting merged branch {branch_id} would give two Main rows of "
                    f"{violation.table} the same natural key. Compaction of this branch is "
                    "paused; Main still reads both rows. Resolve the duplicate, then queue "
                    "the branch again."
                ),
                fingerprint=f"main_compaction_unique:{branch_id}:{violation.table}",
                details={"table": violation.table, "detail": str(violation)},
            )
            return "paused"
        except UnpromotedHistory as unpromoted:
            # Nothing was purged: the guard runs before the purge deletes a row.
            session.rollback()
            _pause(
                session,
                run_id,
                lease_token,
                branch_id,
                message=f"paused: {unpromoted}",
                title="Main compaction paused: merged history not on Main",
                detail=(
                    f"Merged branch {branch_id} still holds history rows the current merge "
                    f"carries to Main ({unpromoted}). Its purge would delete them, so "
                    "compaction of this branch is paused. Run the repair with --apply, then "
                    "queue the branch again."
                ),
                fingerprint=f"main_compaction_unpromoted:{branch_id}",
                details={"pending": unpromoted.pending},
            )
            return "paused"
        lease.check()
        lease.prepare_terminalization()
        complete_compaction_run(
            session,
            run_id=run_id,
            lease_token=lease_token,
            outcome=outcome,
            progress=_progress_json(progress, pacer, timer),
        )
        session.commit()
        return outcome


def _progress_json(progress: CompactionProgress, pacer: CompactionPacer, timer: Any) -> dict:
    return {
        **progress.as_json(throttled_seconds=pacer.throttled_seconds),
        "pacing": pacer.as_json(),
        "stage_timings": timer.snapshot(),
    }


def _pause(
    session: Any,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    branch_id: uuid.UUID,
    *,
    message: str,
    title: str,
    detail: str,
    fingerprint: str,
    details: dict[str, Any],
) -> None:
    """Stop compacting this member until an operator queues it again, and alert."""

    from backend.core.runtime import FAILURE_ERROR
    from backend.modules.project_branches.compaction_runs import PAUSED, fail_compaction_run

    logger.error("Main compaction of member %s %s", branch_id, message)
    fail_compaction_run(
        session,
        run_id=run_id,
        lease_token=lease_token,
        message=message,
        failure_kind=FAILURE_ERROR,
        status=PAUSED,
    )
    _alert(
        session,
        title=title,
        message=detail,
        fingerprint=fingerprint,
        details={"branch_id": str(branch_id), **details},
    )
    session.commit()


def _alert(
    session: Any, *, title: str, message: str, fingerprint: str, details: dict[str, Any]
) -> None:
    try:
        from backend.models.communications.alert_channels import SEVERITY_CRITICAL
        from backend.modules.alerting import dispatch_alert
        from backend.modules.alerting.http_poster import default_poster

        dispatch_alert(
            session,
            severity=SEVERITY_CRITICAL,
            title=title,
            message=message,
            fingerprint=fingerprint,
            poster=default_poster(),
            details=details,
        )
    except Exception:  # noqa: BLE001 - the paused run row is the durable record
        logger.exception("Main compaction pause alert failed for member %s", details["branch_id"])


def _record_failure(
    *,
    run_id: uuid.UUID,
    lease_token: uuid.UUID,
    message: str,
    failure_kind: str | None = None,
) -> None:
    """Terminalize a run guard_run could not complete normally.

    Every arm but one is a real failure. The deadline arm is not: compaction
    is resumable background cleanup, so a run that spent its whole
    budget relabelling rows and made progress ends the way an
    incomplete-table slice already does (``compaction_member.INCOMPLETE``),
    not failed. ``deadline_breach_outcome`` reads the same policy the
    recovery sweep uses (``COMPACTION_RUN_KIND.deadline_continues_status``),
    so a run terminalized here and one terminalized by the sweep agree.
    """

    import backend.workers.runtime as runtime
    from backend.core.runtime import FAILURE_DEADLINE_EXCEEDED, FAILURE_ERROR, RunLeaseLost
    from backend.core.runtime.contract import deadline_breach_outcome
    from backend.models.project_main_members import ProjectMainCompactionRun
    from backend.modules.project_branches.compaction_runs import (
        complete_compaction_run,
        fail_compaction_run,
    )

    try:
        with runtime.get_session() as session:
            if failure_kind == FAILURE_DEADLINE_EXCEEDED:
                run = session.get(ProjectMainCompactionRun, run_id)
                if run is not None:
                    status, continuing_failure_kind = deadline_breach_outcome(
                        COMPACTION_RUN_KIND, run
                    )
                    if status is not None and continuing_failure_kind is None:
                        started_at = int(run.work_units_done_at_start or 0)
                        done_this_run = max(0, int(run.work_units_done or 0) - started_at)
                        logger.info(
                            "Main compaction run %s hit its budget with %d rows relabelled "
                            "this run; ending as %s, not failed",
                            run_id,
                            done_this_run,
                            COMPACTION_RUN_KIND.deadline_continues_stage,
                        )
                        complete_compaction_run(
                            session,
                            run_id=run_id,
                            lease_token=lease_token,
                            outcome=COMPACTION_RUN_KIND.deadline_continues_stage or "incomplete",
                            progress=run.progress if isinstance(run.progress, dict) else {},
                        )
                        session.commit()
                        return
            fail_compaction_run(
                session,
                run_id=run_id,
                lease_token=lease_token,
                message=message,
                failure_kind=failure_kind or FAILURE_ERROR,
            )
            session.commit()
    except RunLeaseLost:
        logger.warning("Main compaction run %s could not record its failure", run_id)
    except Exception:  # noqa: BLE001
        logger.exception("Main compaction run %s could not record terminal state", run_id)


__all__ = ["execute_compaction_run", "run_main_compaction_actor"]
