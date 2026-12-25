"""Hand a finished run's unread webhook events back to the connection's inbox.

A connector_event run claims a connection's unread events when it starts
(``connector_webhook_events.pipeline_run_id``). The sync step's job then takes
the claim over (``job_id``) and either marks each event processed or, when the
job ends without reading them, releases them itself. A run can also end
without that job ever owning the events: it was cancelled or failed before
the sync step dispatched, the step refused the connection, or it reused a
job some other run already had open. Those events would stay claimed by a
run that will never read them, so the next listener run could never see them.

``release_run_events`` is called wherever a run becomes terminal.
``release_terminal_run_claims`` is the recovery sweep for claims left by a
run that ended before this release ran (or on an older release).
"""

from __future__ import annotations

import typing
import uuid
from typing import Any

from sqlalchemy import CursorResult, or_, update
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.connectors.webhook_events import ConnectorWebhookEvent
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.modules.managed_pipelines.runs.state import TERMINAL_RUN_STATUSES


def _unread_and_unowned() -> tuple[Any, ...]:
    return (
        col(ConnectorWebhookEvent.processed_at).is_(None),
        col(ConnectorWebhookEvent.job_id).is_(None),
    )


def release_run_events(session: Session, run_id: uuid.UUID) -> int:
    """Return the events this run claimed but no job of its took over."""
    # Webhook receipts and claims belong to Main; a branch run cannot own them.
    if current_project_branch_id() is not None:
        return 0
    result = typing.cast(
        CursorResult[Any],
        session.execute(
            update(ConnectorWebhookEvent)
            .where(
                col(ConnectorWebhookEvent.pipeline_run_id) == run_id,
                *_unread_and_unowned(),
            )
            .values(pipeline_run_id=None)
        ),
    )
    return result.rowcount


def release_terminal_run_claims(session: Session, *, limit: int) -> int:
    """Release events still claimed by runs that have ended or no longer exist."""
    ended_runs = (
        select(ConnectorWebhookEvent.pipeline_run_id)
        .outerjoin(
            ManagedPipelineRun,
            col(ManagedPipelineRun.id) == col(ConnectorWebhookEvent.pipeline_run_id),
        )
        .where(
            col(ConnectorWebhookEvent.pipeline_run_id).is_not(None),
            or_(
                col(ManagedPipelineRun.id).is_(None),
                col(ManagedPipelineRun.status).in_(TERMINAL_RUN_STATUSES),
            ),
            *_unread_and_unowned(),
        )
        .distinct()
        .limit(limit)
    )
    released = 0
    for run_id in session.exec(ended_runs).all():
        if run_id is not None:
            released += release_run_events(session, run_id)
    return released


__all__ = ["release_run_events", "release_terminal_run_claims"]
