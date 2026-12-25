"""Admin endpoints for the scheduled task registry."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from croniter import croniter
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel

import backend.core.ops.scheduled_tasks as task_ops
from backend.api.auth import require_system_admin
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.models.operations.scheduled_task_states import (
    ScheduledTaskState,
    ScheduledTaskStateRead,
)

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/admin/scheduled-tasks", tags=["admin", "scheduled-tasks"])


class ScheduledTaskListResponse(BaseModel):
    tasks: list[ScheduledTaskStateRead]


class ScheduledTaskConfigUpdate(BaseModel):
    cron: str | None = None
    enabled: bool | None = None


def scheduled_task_read(
    task: task_ops.PeriodicTask, state: ScheduledTaskState | None
) -> ScheduledTaskStateRead:
    effective = task_ops.apply_state_overrides(task, state)
    return ScheduledTaskStateRead(
        task_name=task.name,
        description=task.description,
        cron=effective.cron,
        enabled=effective.enabled,
        default_cron=task.cron,
        default_enabled=task.enabled,
        cron_override=state.cron_override if state else None,
        enabled_override=state.enabled_override if state else None,
        last_run_at=state.last_run_at if state else None,
        last_status=state.last_status if state else None,
        last_error=state.last_error if state else None,
        last_duration_ms=state.last_duration_ms if state else None,
        progress_phase=state.progress_phase if state else None,
        progress_message=state.progress_message if state else None,
        progress_current=state.progress_current if state else None,
        progress_total=state.progress_total if state else None,
        progress_updated_at=state.progress_updated_at if state else None,
        cancel_requested_at=state.cancel_requested_at if state else None,
        next_run_at=state.next_run_at if state else None,
    )


def registered_scheduled_task(task_name: str) -> task_ops.PeriodicTask:
    registry = task_ops.get_registry()
    task = next((t for t in registry if t.name == task_name), None)
    if task is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Scheduled task not found: {task_name}",
        )
    return task


@router.get("", response_model=ScheduledTaskListResponse)
def list_scheduled_tasks(
    _admin: AuthUser = Depends(require_system_admin),
) -> ScheduledTaskListResponse:
    """Return all registered periodic tasks with their state."""
    with get_session() as session:
        tasks: list[ScheduledTaskStateRead] = []
        for task in task_ops.get_registry():
            state = session.get(ScheduledTaskState, task.name)
            tasks.append(scheduled_task_read(task, state))
        return ScheduledTaskListResponse(tasks=tasks)


@router.post("/{task_name}/run", response_model=ScheduledTaskStateRead)
def run_task_now(
    task_name: str,
    request: Request,
    _admin: AuthUser = Depends(require_system_admin),
) -> ScheduledTaskStateRead:
    """Run a registered task immediately, regardless of its cron schedule.

    The API only records a queued state and enqueues a worker actor; the
    task itself runs in Dramatiq so long jobs cannot occupy an API worker
    thread or freeze the admin page.
    """
    task = registered_scheduled_task(task_name)

    with get_session() as session:
        claimed = False
        try:
            # Locked so the scheduler tick cannot claim the same row meanwhile.
            state = session.get(ScheduledTaskState, task.name, with_for_update=True)
            if state is None:
                state = ScheduledTaskState(task_name=task.name)
            effective = task_ops.apply_state_overrides(task, state)
            if not effective.enabled:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Scheduled task is disabled.",
                )
            if state.last_status in task_ops.IN_FLIGHT_STATUSES:
                # A second run of a task already queued or running (the
                # nightly pg_dump) would run the two concurrently.
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=f"Scheduled task is already {state.last_status}.",
                )
            claimed_at = datetime.now(timezone.utc)
            task_ops.mark_queued(
                state, claimed_at, task_ops.compute_next_run(effective.cron, claimed_at)
            )
            session.add(state)
            session.commit()
            session.refresh(state)
            claimed = True

            from backend.workers.schedules.tasks import dispatch_claimed_task

            dispatch_claimed_task(effective, state, manual=True)
        except HTTPException:
            raise
        except Exception as exc:
            logger.exception("Manual scheduled task %s failed to queue", task_name)
            if claimed:
                # Otherwise the row stays ``queued`` with no message, and the
                # scheduler skips the task until the row is reconciled.
                task_ops.record_failure(
                    session, task.name, f"Could not queue the task for a worker: {exc}"
                )
            record_event(
                session=session,
                event_type="scheduled_task.manual_run",
                outcome="failure",
                actor=_admin,
                target_type="scheduled_task",
                target_id=task_name,
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
                details={"error": str(exc)[:500]},
            )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=str(exc),
            ) from exc

        record_event(
            session=session,
            event_type="scheduled_task.manual_run",
            outcome="queued",
            actor=_admin,
            target_type="scheduled_task",
            target_id=task_name,
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "status": state.last_status,
            },
        )
        return scheduled_task_read(task, state)


@router.post("/{task_name}/cancel", response_model=ScheduledTaskStateRead)
def cancel_task_run(
    task_name: str,
    request: Request,
    _admin: AuthUser = Depends(require_system_admin),
) -> ScheduledTaskStateRead:
    """Request cancellation for a queued or running scheduled task."""
    task = registered_scheduled_task(task_name)

    now = datetime.now(timezone.utc)
    with get_session() as session:
        state = session.get(ScheduledTaskState, task.name)
        if state is None or state.last_status not in {"queued", "running", "cancelling"}:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Scheduled task is not queued or running.",
            )

        state.cancel_requested_at = now
        if state.last_status == "queued":
            state.last_status = "cancelled"
            state.last_error = None
            state.progress_phase = "cancelled"
            state.progress_message = "Task was cancelled before a worker started."
        else:
            state.last_status = "cancelling"
            state.progress_phase = "cancelling"
            state.progress_message = (
                "Cancellation requested. Worker will stop at the next safe checkpoint."
            )
        state.progress_updated_at = now
        session.add(state)

        record_event(
            session=session,
            event_type="scheduled_task.cancel",
            outcome="requested",
            actor=_admin,
            target_type="scheduled_task",
            target_id=task_name,
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"status": state.last_status},
        )
        session.commit()
        session.refresh(state)
        return scheduled_task_read(task, state)


@router.patch("/{task_name}/config", response_model=ScheduledTaskStateRead)
def update_task_config(
    task_name: str,
    payload: ScheduledTaskConfigUpdate,
    request: Request,
    _admin: AuthUser = Depends(require_system_admin),
) -> ScheduledTaskStateRead:
    """Persist operator schedule overrides for one registered task."""
    task = registered_scheduled_task(task_name)
    changed_fields = payload.model_fields_set
    with get_session() as session:
        state = session.get(ScheduledTaskState, task.name)
        if state is None:
            state = ScheduledTaskState(task_name=task.name)

        if "cron" in changed_fields:
            cron = payload.cron.strip() if payload.cron is not None else None
            if cron:
                try:
                    croniter(cron)
                except Exception as exc:
                    raise HTTPException(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail="Enter a valid cron expression.",
                    ) from exc
                state.cron_override = None if cron == task.cron else cron
            else:
                state.cron_override = None

        if "enabled" in changed_fields:
            if payload.enabled is None or payload.enabled == task.enabled:
                state.enabled_override = None
            else:
                state.enabled_override = payload.enabled

        effective = task_ops.apply_state_overrides(task, state)
        anchor = datetime.now(timezone.utc)
        state.next_run_at = (
            task_ops.compute_next_run(effective.cron, anchor)
            if effective.enabled
            else None
        )
        session.add(state)
        record_event(
            session=session,
            event_type="scheduled_task.config_update",
            outcome="success",
            actor=_admin,
            target_type="scheduled_task",
            target_id=task_name,
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={
                "cron_override": state.cron_override,
                "enabled_override": state.enabled_override,
            },
        )
        session.commit()
        session.refresh(state)
        return scheduled_task_read(task, state)
