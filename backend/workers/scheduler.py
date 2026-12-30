"""Dispatch due pipeline triggers, maintenance and recoverable durable runs."""

import logging
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from sqlmodel import Session, col, select

import backend.core.db.access_settings  # noqa: F401 -- installs identity stamping
import backend.core.ops.scheduled_tasks as task_ops

# Import @asset registrations so the sensor dispatcher (which runs
# from this scheduler process via the periodic task registry) sees
# real assets. The api process imports this from main.py.
import backend.modules.asset_graph.assets  # noqa: F401

# Import concrete sensor registrations so the dispatcher's pattern-match
# registry is populated when the scheduler dispatches its tick.
import backend.modules.asset_graph.sensors.concrete  # noqa: F401
import backend.modules.managed_pipelines.runs.streaming as _streaming
from backend.config import settings
from backend.core.connectors.jobs.dispatch import (
    acquire_dispatch_lock,
    bind_dispatch_lock_owner,
    connector_sync_dispatch_is_dead_lettered,
    dispatch_lock_owner,
)
from backend.core.connectors.jobs.retries import (
    RETRY_PHASE,
    claimed_retry_is_stale,
    claimed_retry_phase_clause,
    retry_is_recoverable,
    retry_phase_clause,
    rotate_retry_token,
    unclaimed_first_dispatch_clause,
)
from backend.core.settings.store import load_overrides
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.operations.scheduled_task_states import ScheduledTaskState
from backend.models.pipelines.enums import ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.models.projects.projects import Project
from backend.modules.managed_pipelines.dispatch.queue import queue_pipeline_advance
from backend.modules.modeling.recovery import recover_model_runs, recover_model_serving
from backend.workers.agent_goals import enqueue_agent_goal_continuation
from backend.workers.pipeline_offers import runs_with_outstanding_offers
from backend.workers.scheduler_runtime import METRICS_PORT_ENV, start_metrics_server  # noqa: F401
from backend.workers.schedules.tasks import dispatch_claimed_task

logger = logging.getLogger("lodge.scheduler")

TICK_SECONDS = 60
MANAGED_PIPELINE_NUDGE_AFTER_SECONDS = 10
MANAGED_PIPELINE_NUDGE_LIMIT = 25
AGENT_GOAL_CONTINUATION_LIMIT = 25
CONNECTOR_RETRY_RECOVERY_GRACE_SECONDS = 60
CONNECTOR_RETRY_CLAIM_STALE_SECONDS = 900
CONNECTOR_RETRY_RECOVERY_LIMIT = 25
# A first-dispatch sync (never entered the retry lifecycle, so no
# ``transient_retry_token``) whose worker died without the graceful-shutdown
# handler (SIGKILL after the grace period, an OOM kill, a crash) keeps its
# job ``running`` forever with no error. A healthy sync heartbeats
# ``updated_at`` on every persisted progress write (at most every couple of
# seconds while rows flow, and during 429 backoff via the wait status), so a
# thirty-minute quiet heartbeat means the worker is gone, not slow.
CONNECTOR_SYNC_STALL_SECONDS = 1800


def _tick_connector_retries(session: Session) -> int:
    """Redrive interrupted connector syncs and missed transient retries.

    Covers three shapes of abandonment: a waiting retry whose delayed broker
    message was never consumed, a claimed retry whose worker died mid-run,
    and a first-dispatch sync whose worker was killed before it ever entered
    the retry lifecycle (the job row stays ``running`` with a dead heartbeat).
    """

    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import active_project_branch_scopes

    recovered = 0
    for project_branch_id in list(active_project_branch_scopes(session)):
        with selected_branch_scope(project_branch_id):
            recovered += _tick_connector_retries_in_scope(session)
    return recovered


def _fail_syncs_without_a_connector(session: Session, now: datetime) -> None:
    """End syncs whose connector was removed while they ran.

    Removing a connector clears it from its jobs, so nothing can run the sync
    again and the row would read ``running`` forever.
    """
    orphaned = session.exec(
        select(IngestionJob)
        .where(IngestionJob.job_type == "connector_sync")
        .where(IngestionJob.status == "running")
        .where(col(IngestionJob.connector_id).is_(None))
        .where(IngestionJob.updated_at <= now - timedelta(seconds=CONNECTOR_SYNC_STALL_SECONDS))
        .limit(CONNECTOR_RETRY_RECOVERY_LIMIT)
        .with_for_update(skip_locked=True)
    ).all()
    for job in orphaned:
        job.status = "failed"
        job.error_message = "The connection was removed before this import finished."
        job.completed_at = now
        session.add(job)


def _tick_connector_retries_in_scope(session: Session) -> int:
    """Claim and enqueue missed retries in exactly the selected branch."""

    from backend.workers.ingest import process_connector_sync

    now = datetime.now(timezone.utc)
    _fail_syncs_without_a_connector(session, now)
    waiting_candidates = session.exec(
        select(IngestionJob)
        .where(IngestionJob.job_type == "connector_sync")
        .where(IngestionJob.status == "running")
        .where(col(IngestionJob.connector_id).is_not(None))
        .where(retry_phase_clause())
        .order_by(IngestionJob.updated_at.asc())
        .limit(CONNECTOR_RETRY_RECOVERY_LIMIT)
        .with_for_update(skip_locked=True)
    ).all()
    claimed_candidates = session.exec(
        select(IngestionJob)
        .where(IngestionJob.job_type == "connector_sync")
        .where(IngestionJob.status == "running")
        .where(col(IngestionJob.connector_id).is_not(None))
        .where(claimed_retry_phase_clause())
        .order_by(IngestionJob.updated_at.asc())
        .limit(CONNECTOR_RETRY_RECOVERY_LIMIT)
        .with_for_update(skip_locked=True)
    ).all()
    # First-dispatch syncs killed outside the retry lifecycle: no
    # ``transient_retry_token`` exists yet, so neither clause above can see
    # them.
    stall_before = now - timedelta(seconds=CONNECTOR_SYNC_STALL_SECONDS)
    interrupted_candidates = session.exec(
        select(IngestionJob)
        .where(IngestionJob.job_type == "connector_sync")
        .where(IngestionJob.status == "running")
        .where(col(IngestionJob.connector_id).is_not(None))
        .where(unclaimed_first_dispatch_clause())
        .where(IngestionJob.updated_at <= stall_before)
        .order_by(IngestionJob.updated_at.asc())
        .limit(CONNECTOR_RETRY_RECOVERY_LIMIT)
        .with_for_update(skip_locked=True)
    ).all()
    # The three lanes are mutually exclusive on their SQL predicates (retry
    # phase vs. token present vs. token absent), so lane membership IS the
    # classification and no dedup is needed.
    interrupted_ids = {job.id for job in interrupted_candidates}
    dispatches: list[tuple[IngestionJob, str]] = []
    for job in [*waiting_candidates, *claimed_candidates, *interrupted_candidates]:
        connector_id = job.connector_id
        assert connector_id is not None
        details = job.result_details if isinstance(job.result_details, dict) else {}
        retry_token = details.get("transient_retry_token")
        waiting_retry_is_due = retry_is_recoverable(
            job,
            now=now,
            grace_seconds=CONNECTOR_RETRY_RECOVERY_GRACE_SECONDS,
        )
        claimed_retry = details.get("phase") != RETRY_PHASE and isinstance(retry_token, str)
        interrupted_sync_is_stalled = job.id in interrupted_ids
        if not waiting_retry_is_due and not claimed_retry and not interrupted_sync_is_stalled:
            continue
        claimed_retry_is_dead = claimed_retry and connector_sync_dispatch_is_dead_lettered(
            job.id,
            connector_id,
            retry_token=retry_token,
        )
        owner = dispatch_lock_owner(connector_id)
        claimed_retry_is_abandoned = owner in {None, "1", str(job.id)} and claimed_retry_is_stale(
            job,
            now=now,
            grace_seconds=CONNECTOR_RETRY_CLAIM_STALE_SECONDS,
        )
        if (
            not waiting_retry_is_due
            and not claimed_retry_is_dead
            and not claimed_retry_is_abandoned
            and not interrupted_sync_is_stalled
        ):
            continue
        if owner not in {None, "1", str(job.id)}:
            logger.warning(
                "Connector retry job %s cannot recover while lock belongs to %s",
                job.id,
                owner,
            )
            if interrupted_sync_is_stalled:
                # Re-age the row so it stops pinning the front of the
                # oldest-first recovery page every tick while the foreign
                # lock lives; it becomes eligible again one stall window
                # after the bump.
                job.updated_at = now
                session.add(job)
            continue
        if owner is None and not acquire_dispatch_lock(connector_id):
            continue
        bind_dispatch_lock_owner(connector_id, job.id)
        dispatches.append((job, rotate_retry_token(job, now=now)))
        session.add(job)
    session.commit()

    recovered = 0
    for job, retry_token in dispatches:
        project_branch_id = (
            str(job.project_branch_id) if job.project_branch_id is not None else None
        )
        try:
            process_connector_sync.send_with_options(
                kwargs={
                    "job_id": str(job.id),
                    "connector_id": str(job.connector_id),
                    "project_branch_id": project_branch_id,
                    "retry_token": retry_token,
                },
                project_branch_id=project_branch_id,
                tenant_id=str(job.tenant_id) if job.tenant_id is not None else None,
            )
        except Exception:
            logger.exception("Failed to redrive connector retry job %s", job.id)
        else:
            recovered += 1
            logger.info("Redrove missed connector retry job %s", job.id)
    return recovered


def _tick_scheduled_tasks(session: Session) -> int:
    """Run periodic task registry entries that are due. Returns run count.

    Each task catches its own exceptions and records them in
    scheduled_task_state.last_error. This function only surfaces
    unexpected errors from the registry walk itself.
    """
    if not settings.scheduled_tasks_enabled:
        return 0

    now = datetime.now(timezone.utc)
    run_count = 0
    registry = task_ops.get_registry()
    try:
        task_ops.reconcile_interrupted_runs(session, registry, now=now)
    except Exception:
        session.rollback()
        logger.exception("Failed to reconcile interrupted scheduled task runs")

    for task in registry:
        # Read current state without a row lock; locking happens inside
        # run_task when we know we intend to run it.
        state = session.get(ScheduledTaskState, task.name)
        effective_task = task_ops.apply_state_overrides(task, state)
        if not effective_task.enabled:
            continue
        if not task_ops.is_due(state, now):
            continue

        if effective_task.runs_on_worker:
            if _dispatch_to_worker(session, effective_task, now, state):
                run_count += 1
            continue

        logger.info(
            "Periodic task %s due (cron=%s, last_run=%s) -> running",
            effective_task.name,
            effective_task.cron,
            state.last_run_at if state else None,
        )
        try:
            result = task_ops.run_task(session, effective_task, now=now)
        except Exception:
            logger.exception("Failed to run scheduled task %s", task.name)
            continue

        if result.last_status == "success":
            logger.info(
                "Periodic task %s completed in %dms",
                task.name,
                result.last_duration_ms or 0,
            )
        else:
            logger.warning(
                "Periodic task %s failed: %s",
                task.name,
                result.last_error or "(no error message)",
            )
        run_count += 1

    return run_count


def _dispatch_to_worker(
    session: Session,
    task: task_ops.PeriodicTask,
    now: datetime,
    state: ScheduledTaskState | None,
) -> bool:
    """Claim a due ``runs_on_worker`` task and enqueue it. True when queued.

    Only the claim and the send happen in the tick; the handler runs on the
    worker, so a long task (the nightly pg_dump) never holds the tick.
    """
    logger.info(
        "Periodic task %s due (cron=%s, last_run=%s) -> queued on worker",
        task.name,
        task.cron,
        state.last_run_at if state else None,
    )
    try:
        claimed = task_ops.claim_for_worker(session, task, now=now)
    except Exception:
        session.rollback()
        logger.exception("Failed to claim scheduled task %s for a worker", task.name)
        return False
    if claimed is None:
        return False
    try:
        dispatch_claimed_task(task, claimed)
    except Exception as exc:
        logger.exception("Failed to enqueue scheduled task %s on a worker", task.name)
        try:
            task_ops.record_failure(
                session, task.name, f"Could not queue the task for a worker: {exc}"
            )
        except Exception:
            # The tick must reach the remaining tasks; reconcile closes the
            # orphaned ``queued`` row after its running window.
            session.rollback()
            logger.exception("Failed to record dispatch failure for %s", task.name)
        return False
    return True


def _tick_managed_pipeline_runs(session: Session) -> int:
    """Re-enqueue open managed-pipeline runs that have not made recent progress."""

    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.core.project_branches.runtime import active_project_branch_scopes

    scopes = list(active_project_branch_scopes(session))
    nudged = 0
    for project_branch_id in scopes:
        with selected_branch_scope(project_branch_id):
            nudged += _tick_managed_pipeline_runs_in_scope(session)
    return nudged


def _tick_managed_pipeline_runs_in_scope(session: Session) -> int:
    """Nudge explicit runs owned by exactly the currently selected branch."""

    now = datetime.now(timezone.utc)
    quiet_before = now - timedelta(seconds=MANAGED_PIPELINE_NUDGE_AFTER_SECONDS)
    candidates = session.exec(
        select(ManagedPipelineRun, Project.owner_id)
        .join(Project, Project.id == ManagedPipelineRun.project_id)
        .where(
            col(ManagedPipelineRun.status).in_(
                [
                    ManagedPipelineRunStatus.PENDING.value,
                    ManagedPipelineRunStatus.RUNNING.value,
                ]
            )
        )
        .where(
            (col(ManagedPipelineRun.status) == ManagedPipelineRunStatus.PENDING.value)
            | (col(ManagedPipelineRun.updated_at) <= quiet_before)
        )
        .order_by(ManagedPipelineRun.updated_at.asc())
        .limit(MANAGED_PIPELINE_NUDGE_LIMIT)
        .with_for_update(skip_locked=True)
    ).all()
    if not candidates:
        session.commit()
        return 0

    # An outstanding offer is queued or deferred, not lost: another message
    # for the run would only wait behind it (backend/workers/pipeline_offers.py).
    offered = runs_with_outstanding_offers(run.id for run, _owner in candidates)
    nudged = 0
    for run, owner_id in candidates:
        if run.id in offered or not _should_nudge_pipeline_run(run, now):
            continue
        queue_pipeline_advance(session, run, actor_id=run.actor_id or owner_id)
        nudged += 1
    session.commit()
    return nudged


def _should_nudge_pipeline_run(run: ManagedPipelineRun, now: datetime) -> bool:
    return not _streaming.waiting_for_next_window(run, now)


def _tick_agent_goals(session: Session) -> int:
    """Dispatch goals whose live run heartbeat expired or never started."""
    from backend.core.agent.goal_state import claim_due_goal_continuations

    goal_ids = claim_due_goal_continuations(
        session,
        limit=AGENT_GOAL_CONTINUATION_LIMIT,
    )
    dispatched = 0
    for goal_id in goal_ids:
        try:
            enqueue_agent_goal_continuation(goal_id)
        except Exception:
            # The two-minute claim deadline makes a broker outage
            # self-healing without allowing parallel scheduler dispatch.
            logger.exception("Failed to dispatch agent goal %s", goal_id)
        else:
            dispatched += 1
    return dispatched


def _tick_pipeline_triggers(session: Session) -> int:
    from backend.modules.managed_pipelines import dispatch_due_pipeline_triggers

    result = dispatch_due_pipeline_triggers(session)
    session.commit()
    return result.dispatched_runs


def _run_lane(session: Session, lane: Callable[[Session], int]) -> int:
    """Run one dispatch lane. A lane that fails must not stop the ones after it.

    One bad row in one project would otherwise hold up pipelines, schedules and
    chats for everyone until somebody removed it by hand.
    """
    try:
        return lane(session)
    except Exception:
        session.rollback()
        logger.exception("Scheduler lane %s failed", getattr(lane, "__name__", lane))
        return 0


def _tick(session: Session) -> tuple[int, int, int, int, int, int, int]:
    """Run one full scheduler tick across every durable dispatch lane.

    Returns connector syncs, retry recoveries, periodic tasks, pipeline nudges,
    and goal continuations.
    """
    from backend.core.connectors.webhooks.dispatch import recover_pending_events
    from backend.workers.app_build import recover_app_builds
    from backend.workers.library_transfers import recover_library_transfers

    load_overrides(session)
    retry_recoveries = (
        _run_lane(session, _tick_connector_retries)
        + _run_lane(session, recover_library_transfers)
        + _run_lane(session, recover_app_builds)
    )
    syncs = _run_lane(session, _tick_pipeline_triggers) + _run_lane(session, recover_pending_events)
    pipeline_runs = _run_lane(session, _tick_managed_pipeline_runs)
    goal_continuations = _run_lane(session, _tick_agent_goals)
    model_runs = _run_lane(session, recover_model_runs)
    model_serving = _run_lane(session, recover_model_serving)
    tasks_run = _run_lane(session, _tick_scheduled_tasks)
    return (
        syncs,
        retry_recoveries,
        tasks_run,
        pipeline_runs,
        goal_continuations,
        model_runs,
        model_serving,
    )


def main() -> None:
    from backend.workers.scheduler_runtime import run_scheduler

    run_scheduler(_tick, tick_seconds=TICK_SECONDS)


if __name__ == "__main__":
    main()
