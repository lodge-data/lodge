"""Active-run advancement and scheduler composition for managed pipelines."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime, timezone
from typing import Optional

from sqlmodel import Session, col, select

from backend.models.pipelines import ManagedPipelineRun, ManagedPipelineRunStatus
from backend.modules.managed_pipelines.dispatch.contracts import ManagedPipelineDispatchSummary
from backend.modules.managed_pipelines.dispatch.queue import queue_pipeline_advance

DispatchDueTriggers = Callable[..., ManagedPipelineDispatchSummary]


def advance_active_pipeline_runs(
    session: Session,
    *,
    now: Optional[datetime] = None,
    limit: int = 100,
) -> ManagedPipelineDispatchSummary:
    runs = list(
        session.exec(
            select(ManagedPipelineRun)
            .where(
                col(ManagedPipelineRun.status).in_(
                    [ManagedPipelineRunStatus.PENDING.value, ManagedPipelineRunStatus.RUNNING.value]
                )
            )
            .order_by(col(ManagedPipelineRun.created_at))
            .limit(limit)
        ).all()
    )
    advanced = 0
    for run in runs:
        queue_pipeline_advance(session, run)
        advanced += 1
    return ManagedPipelineDispatchSummary(
        advanced_runs=advanced,
        dispatched_runs=0,
        failed_runs=0,
    )


def run_managed_pipeline_scheduler_tick(
    session: Session,
    *,
    advance_active_pipeline_runs_fn: DispatchDueTriggers,
    dispatch_due_pipeline_triggers_fn: DispatchDueTriggers,
    now: Optional[datetime] = None,
) -> ManagedPipelineDispatchSummary:
    now = now or _utcnow()
    advanced = advance_active_pipeline_runs_fn(session, now=now)
    dispatched = dispatch_due_pipeline_triggers_fn(session, now=now)
    return ManagedPipelineDispatchSummary(
        advanced_runs=advanced.advanced_runs,
        dispatched_runs=dispatched.dispatched_runs,
        failed_runs=advanced.failed_runs + dispatched.failed_runs,
        triggers_scanned=dispatched.triggers_scanned,
        triggers_due=dispatched.triggers_due,
    )


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)
