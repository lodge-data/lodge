"""Scheduled transform dispatch.

Thin wrapper around :func:`backend.core.transforms.scheduler.dispatch_due_transforms`
that the periodic-task framework invokes on a cron schedule.
The wrapper records a hash-chained ``transform.dispatch.scheduled``
audit event with the tick's outcome counts so the admin SLO
panel + compliance trail can reconstruct each scheduler run.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.core.ops.audit_log import record_event
from backend.core.transforms.scheduler import dispatch_due_transforms

logger = logging.getLogger(__name__)


def run_scheduled_transform_dispatch(session: Session) -> None:
    result = dispatch_due_transforms(session)
    session.commit()

    for stopped in result.stopped:
        record_event(
            session=session,
            event_type="transform.schedule.stopped",
            actor=None,
            actor_email="scheduler",
            target_type="transform",
            target_id=str(stopped.transform_id),
            details={
                "reason": "The person this schedule ran for can no longer edit it",
                "project_id": str(stopped.project_id),
                "responsible_user_id": (
                    str(stopped.responsible_user_id) if stopped.responsible_user_id else None
                ),
                "schedule_cron": stopped.schedule_cron,
                "auto_rerun_on_upstream": stopped.auto_rerun_on_upstream,
            },
        )

    record_event(
        session=session,
        event_type="transform.dispatch.scheduled",
        actor=None,
        actor_email="scheduler",
        details={
            "scanned": result.scanned,
            "cron_due": result.cron_due,
            "upstream_due": result.upstream_due,
            "dispatched": result.dispatched,
            "failed": result.failed,
            "stopped": len(result.stopped),
            "truncated": result.truncated,
        },
    )
