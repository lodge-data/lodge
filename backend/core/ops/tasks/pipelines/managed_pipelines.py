"""Scheduled managed-pipeline dispatcher.

The handler advances active governed pipeline runs and dispatches due
interval/cron triggers. Connector-completion triggers are fired from
the connector worker when the relevant ingestion job reaches complete.
"""

from __future__ import annotations

from sqlmodel import Session

from backend.core.ops.audit_log import record_event
from backend.modules.managed_pipelines import run_managed_pipeline_scheduler_tick


def run_scheduled_managed_pipeline_dispatch(session: Session) -> None:
    result = run_managed_pipeline_scheduler_tick(session)
    session.commit()

    record_event(
        session=session,
        event_type="managed_pipeline.dispatch.scheduled",
        actor=None,
        actor_email="scheduler",
        details={
            "advanced_runs": result.advanced_runs,
            "dispatched_runs": result.dispatched_runs,
            "failed_runs": result.failed_runs,
            "triggers_scanned": result.triggers_scanned,
            "triggers_due": result.triggers_due,
        },
    )
