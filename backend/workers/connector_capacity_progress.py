"""Persist an actionable state when connector work cannot yet be admitted."""

from __future__ import annotations

import uuid
from datetime import timedelta, timezone
from typing import Any

from sqlmodel import Session, select

from backend.core.connectors.jobs.retries import CAPACITY_WAIT_PHASE
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import is_owned_by
from backend.models.base import utcnow
from backend.models.connectors.ingestion_jobs import IngestionJob

WAIT_PHASE = CAPACITY_WAIT_PHASE
WAIT_LABEL = "Waiting for capacity"
WAIT_MESSAGE = "Lodge is waiting for capacity to start this import."
WAIT_HEARTBEAT_INTERVAL = timedelta(minutes=5)


def record_connector_capacity_wait(
    session: Session,
    message: Any,
    tenant_id: uuid.UUID | None,
    *,
    label: str = WAIT_LABEL,
    status_message: str = WAIT_MESSAGE,
) -> tuple[uuid.UUID, uuid.UUID, dict[str, Any] | None] | None:
    """Mark only the pending connector job named by this scoped delivery.

    A stale delivery must not overwrite progress or a terminal result, and
    repeated deferrals do not need another database write.
    """
    if message.actor_name != "process_connector_sync":
        return None
    args: tuple[Any, ...] = tuple(message.args or ())
    kwargs = message.kwargs or {}
    try:
        job_id = uuid.UUID(str(kwargs.get("job_id", args[0] if args else None)))
        connector_id = uuid.UUID(
            str(kwargs.get("connector_id", args[1] if len(args) > 1 else None))
        )
    except (TypeError, ValueError):
        return None
    job = session.exec(
        select(IngestionJob).where(IngestionJob.id == job_id).with_for_update(skip_locked=True)
    ).first()
    if (
        job is None
        or job.tenant_id != tenant_id
        or not is_owned_by(job, current_project_branch_id(), session)
        or job.connector_id != connector_id
        or job.job_type != "connector_sync"
        or job.status != "pending"
    ):
        return None
    details = dict(job.result_details or {})
    now = utcnow()
    updated = job.updated_at
    if updated is not None and updated.tzinfo is None:
        updated = updated.replace(tzinfo=timezone.utc)
    heartbeat_due = updated is None or now - updated >= WAIT_HEARTBEAT_INTERVAL
    if (
        details.get("phase") != WAIT_PHASE
        or details.get("phase_label") != label
        or details.get("status_message") != status_message
        or heartbeat_due
    ):
        details.update(phase=WAIT_PHASE, phase_label=label, status_message=status_message)
        job.result_details = details
        job.updated_at = now
        session.add(job)
        session.commit()
    context = details.get("dispatch_context")
    return job_id, connector_id, context if isinstance(context, dict) else None
