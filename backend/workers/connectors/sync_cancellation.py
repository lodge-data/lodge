"""Connector sync cancellation handling for the ingestion worker."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)


def handle_connector_sync_cancellation(
    *,
    job_id: uuid.UUID,
    connector_id: uuid.UUID,
    processed_so_far: int,
    job_result_details: Callable[[uuid.UUID], dict],
    update_job: Callable[..., None],
    release_dispatch_lock_now: Callable[[], None],
    advance_pipeline_for_connector_job: Callable[..., None],
    clear_cancel_flag: Callable[[uuid.UUID], Any],
) -> None:
    """Record an operator-cancelled connector sync and advance its pipeline."""

    logger.info(
        "Connector sync job %s cancelled by operator after %d processed",
        job_id,
        processed_so_far,
    )
    prior_result_details = job_result_details(job_id)
    dispatch_context = prior_result_details.get("dispatch_context")
    update_job(
        job_id,
        status="cancelled",
        completed_at=datetime.now(timezone.utc),
        error_message="Cancelled by operator",
        result_details=prior_result_details or None,
    )
    release_dispatch_lock_now()
    _release_events(job_id)
    advance_pipeline_for_connector_job(
        connector_id=connector_id,
        job_id=job_id,
        dispatch_context=dispatch_context if isinstance(dispatch_context, dict) else None,
    )
    clear_cancel_flag(job_id)


def _release_events(job_id: uuid.UUID) -> None:
    """A cancelled sync gives its unprocessed webhook events back to the inbox."""
    from backend.workers import runtime
    from backend.workers.connectors.finished_jobs import release_finished_job_events

    try:
        with runtime.get_session() as session:
            release_finished_job_events(session, job_id)
            session.commit()
    except Exception:
        logger.exception("Could not release webhook events of cancelled job %s", job_id)
