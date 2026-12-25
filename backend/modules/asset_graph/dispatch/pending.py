"""Durable coalescing for triggers received during graph execution."""

from __future__ import annotations

from datetime import datetime, timezone
from math import ceil

from sqlalchemy import update
from sqlmodel import Session, col

from backend.models.assets.graph_executions import (
    AssetGraphExecution,
    AssetGraphExecutionStatus,
)
from backend.modules.asset_graph.dispatch.drain_after_commit import (
    remember_pending_retry_time,
    schedule_asset_graph_drain_after_commit,
    take_pending_retry_time,
)


def _aware(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def remember_pending_trigger(row: AssetGraphExecution, event_emitted_at: datetime) -> None:
    event_at = _aware(event_emitted_at)
    previous_at = row.pending_trigger_event_at
    if previous_at is None or _aware(previous_at) < event_at:
        row.pending_trigger_event_at = event_at


def remember_deferred_trigger(
    session: Session, *, row: AssetGraphExecution, event_emitted_at: datetime, not_before: datetime
) -> None:
    remember_pending_trigger(row, event_emitted_at)
    remember_pending_retry_time(session, row.id, _aware(not_before))


def promote_pending_trigger(
    session: Session,
    *,
    row: AssetGraphExecution,
    now: datetime,
) -> bool:
    """Queue one coalesced rerun after an in-flight execution completes."""
    # The caller may have loaded ``row`` before another session committed the
    # pending trigger. A conditional UPDATE reads current PostgreSQL state and
    # consumes the marker atomically instead of trusting that cached object.
    deferred_until = take_pending_retry_time(session, row.id)
    queued_at = max(_aware(now), _aware(deferred_until)) if deferred_until is not None else now
    promoted = session.execute(
        update(AssetGraphExecution)
        .where(col(AssetGraphExecution.id) == row.id)
        .where(col(AssetGraphExecution.pending_trigger_event_at).is_not(None))
        .where(col(AssetGraphExecution.status) != AssetGraphExecutionStatus.CANCELLED)
        .where(col(AssetGraphExecution.cancel_requested_at).is_(None))
        .values(
            status=AssetGraphExecutionStatus.QUEUED,
            attempts=0,
            pending_trigger_event_at=None,
            next_attempt_at=queued_at,
            last_error=None,
            dead_lettered_at=None,
        )
        .returning(col(AssetGraphExecution.id), col(AssetGraphExecution.next_attempt_at)),
        execution_options={"synchronize_session": False},
    ).one_or_none()
    if promoted is None:
        return False
    delay_ms = max(0, ceil((_aware(promoted[1]) - _aware(now)).total_seconds() * 1000))
    schedule_asset_graph_drain_after_commit(
        session, branch_id=row.project_branch_id, delay_ms=delay_ms
    )
    session.expire(row)
    return True


__all__ = ["promote_pending_trigger", "remember_pending_trigger"]
