"""Dramatiq actors that run scheduled tasks on a worker (manual and ``runs_on_worker``)."""

from __future__ import annotations

import logging
import uuid
from dataclasses import replace

import dramatiq

import backend.core.ops.scheduled_tasks as task_ops
import backend.workers.runtime as _runtime
from backend.models.operations.scheduled_task_states import ScheduledTaskState

logger = logging.getLogger(__name__)


def _registered_task(task_name: str) -> task_ops.PeriodicTask | None:
    """Return the registered task, or record a failure on its row when it is gone."""
    task = next(
        (candidate for candidate in task_ops.get_registry() if candidate.name == task_name), None
    )
    if task is None:
        logger.error("Scheduled task %s is not registered", task_name)
        with _runtime.get_session() as session:
            task_ops.record_failure(session, task_name, f"Scheduled task not found: {task_name}")
    return task


def _run_claim(task: task_ops.PeriodicTask, claim: str | None) -> None:
    """Run ``task`` for the claim a message carries, with operator overrides applied."""
    with _runtime.get_session() as session:
        effective = task_ops.apply_state_overrides(task, session.get(ScheduledTaskState, task.name))
        if claim is None:
            task_ops.run_task(session, effective)
            return
        result = task_ops.run_claimed_task(session, effective, claim)
        if result is not None:
            logger.info(
                "Scheduled task %s finished on worker: %s in %dms",
                task.name,
                result.last_status,
                result.last_duration_ms or 0,
            )


# Both actors' 4-hour ``time_limit`` is only the bound for a message sent
# without one; ``dispatch_claimed_task`` sends the task's running window.
@dramatiq.actor(max_retries=0, time_limit=14_400_000)
def run_manual_scheduled_task(task_name: str, claim: str | None = None) -> None:
    """Run one registered scheduled task an admin queued with "run now".

    ``claim`` is the token of the ``queued`` row the API wrote; with it a
    redelivered message (its worker died mid-run) does not run the task twice.
    A message queued before claims existed (one in flight across the deploy
    that added them) carries none and runs unchecked.
    """
    task = _registered_task(task_name)
    if task is None:
        return

    if task_name == "health_compute_6h":
        from backend.modules.health.compute_runs import create_health_compute_run

        def _queue_full_health_run(session):
            run = create_health_compute_run(
                session,
                requested_by=None,
                source="manual",
            )
            plan_health_compute_run.send(str(run.id))

        task = replace(task, handler=_queue_full_health_run)

    _run_claim(task, claim)


@dramatiq.actor(queue_name="maintenance", max_retries=0, time_limit=14_400_000)
def run_scheduled_task_on_worker(task_name: str, claim: str) -> None:
    """Run a ``runs_on_worker`` task the scheduler tick claimed.

    ``maintenance`` is consumed by the on-box worker, which mounts the backup
    volume and holds drain leases the deploy maps to its container.
    """
    task = _registered_task(task_name)
    if task is not None:
        _run_claim(task, claim)


def dispatch_claimed_task(
    task: task_ops.PeriodicTask,
    state: ScheduledTaskState,
    *,
    manual: bool = False,
) -> None:
    """Send the worker message for a claim ``mark_queued`` just wrote.

    The time limit is the task's running window, the same bound as its drain
    lease and its reconcile deadline, so a wedged handler frees its worker
    thread exactly when the scheduler closes the row out.
    """
    actor = run_manual_scheduled_task if manual else run_scheduled_task_on_worker
    actor.send_with_options(
        args=(task.name, task_ops.claim_token(state)),
        time_limit=int(task.running_window().total_seconds() * 1000),
    )


@dramatiq.actor(queue_name="background", max_retries=0, time_limit=3_600_000)  # 1 hour
def plan_health_compute_run(run_id: str) -> None:
    from backend.modules.health.compute_runs import plan_health_compute_run as _plan

    parsed_run_id = uuid.UUID(run_id)
    with _runtime.get_session() as session:

        def enqueue_batch(batch_id: uuid.UUID) -> None:
            process_health_compute_batch.send(str(batch_id))

        _plan(
            session,
            parsed_run_id,
            enqueue_batch=enqueue_batch,
        )


@dramatiq.actor(queue_name="background", max_retries=0, time_limit=3_600_000)  # 1 hour
def process_health_compute_batch(batch_id: str) -> None:
    from backend.modules.health.compute_runs import (
        process_health_compute_batch as _process_batch,
    )

    parsed_batch_id = uuid.UUID(batch_id)
    with _runtime.get_session() as session:
        _process_batch(session, parsed_batch_id)
