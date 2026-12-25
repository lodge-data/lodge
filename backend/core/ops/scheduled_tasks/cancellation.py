"""Shared cancellation and progress primitives for worker-backed operational tasks."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session

from backend.models.operations.scheduled_task_states import ScheduledTaskState


class ScheduledTaskCancelled(Exception):
    """Raised by a scheduled task handler after cooperative cancellation."""


def raise_if_task_cancelled(session: Session, task_name: str, message: str) -> None:
    """Raise ``ScheduledTaskCancelled(message)`` once an operator asked ``task_name`` to stop.

    Reads on its own connection so the handler's open transaction neither
    hides the request nor is disturbed by the read.
    """
    with Session(session.get_bind()) as state_session:
        row = state_session.get(ScheduledTaskState, task_name)
        if (
            row is not None
            and row.cancel_requested_at is not None
            and row.last_status in {"cancelling", "cancelled"}
        ):
            raise ScheduledTaskCancelled(message)


def report_task_progress(
    session: Session,
    task_name: str,
    *,
    phase: str,
    message: str,
    current: Optional[int] = None,
    total: Optional[int] = None,
) -> None:
    """Persist progress for ``task_name`` on its own connection, visible mid-run."""
    with Session(session.get_bind()) as state_session:
        row = state_session.get(ScheduledTaskState, task_name)
        if row is None:
            row = ScheduledTaskState(task_name=task_name)
        row.progress_phase = phase[:64]
        row.progress_message = message[:2048]
        row.progress_current = current
        row.progress_total = total
        row.progress_updated_at = datetime.now(timezone.utc)
        state_session.add(row)
        state_session.commit()
