"""Connector sync completion handling for the ingestion worker."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from backend.workers.connectors.branch_state import writable_connector
from backend.workers.connectors.finished_jobs import (
    provider_retry_not_before,
    release_finished_job_events,
)
from backend.workers.connectors.sync_runner import processed_file_count

logger = logging.getLogger(__name__)


def complete_connector_sync(
    *,
    job_id: uuid.UUID,
    connector_id: uuid.UUID,
    connector_type: str,
    started_at: float,
    sync_result: Any,
    result_details: dict,
    prior_result_details: dict,
    cumulative_processed_document_ids: set[uuid.UUID],
    prior_document_count: int,
    prior_processed_files: int,
    prior_skipped_files: int,
    prior_failed_files: int,
    prior_total_files: int,
    transient_failure_escalation_threshold: int,
    get_session: Callable[[], Any],
    update_job: Callable[..., None],
    release_dispatch_lock_now: Callable[[], None],
    advance_pipeline_for_connector_job: Callable[..., None],
    connector_error_from_sync_result: Callable[[Any], Any],
) -> None:
    """Persist connector/job success or stream-level failure state."""

    dispatch_context = prior_result_details.get("dispatch_context")
    final_result_details = dict(prior_result_details)
    final_result_details.update(result_details)
    final_processed_files = processed_file_count(
        prior_processed_files=prior_processed_files,
        prior_document_count=prior_document_count,
        attempt_processed=sync_result.processed,
        attempt_document_ids=len(sync_result.processed_document_ids),
        document_ids=cumulative_processed_document_ids,
    )
    final_skipped_files = prior_skipped_files + sync_result.skipped
    final_failed_files = prior_failed_files + sync_result.failed
    final_total_files = max(
        prior_total_files,
        prior_total_files + sync_result.files_found,
        final_processed_files + final_skipped_files + final_failed_files,
    )
    sync_error = connector_error_from_sync_result(sync_result)
    job_status = (
        "complete"
        if sync_result.failed == 0
        else "failed"
        if sync_result.processed == 0
        else "complete"
    )
    sync_outcome = (
        "success"
        if sync_result.failed == 0
        else "failure"
        if sync_result.processed == 0
        else "partial_failure"
    )

    with get_session() as session:
        connector = writable_connector(session, connector_id)
        if connector:
            now = datetime.now(timezone.utc)
            connector.last_sync_at = now
            connector.last_sync_summary = result_details or {}
            if sync_error is None:
                connector.status = "active"
                connector.consecutive_failures = 0
                connector.last_error_at = None
                connector.last_error_kind = None
                connector.retry_not_before = None
            else:
                connector.last_error_at = now
                connector.last_error_kind = sync_error.kind
                connector.consecutive_failures += 1
                connector.retry_not_before = provider_retry_not_before(now, sync_error)
                if sync_error.is_terminal:
                    connector.status = "error"
                else:
                    if connector.consecutive_failures >= transient_failure_escalation_threshold:
                        connector.status = "error"
            session.add(connector)
            release_finished_job_events(session, job_id)
            session.commit()

    update_job(
        job_id,
        status=job_status,
        completed_at=datetime.now(timezone.utc),
        total_files=final_total_files,
        processed_files=final_processed_files,
        skipped_files=final_skipped_files,
        failed_files=final_failed_files,
        error_message="\n".join(sync_result.errors) if sync_result.errors else None,
        result_details=final_result_details or None,
    )
    release_dispatch_lock_now()
    advance_pipeline_for_connector_job(
        connector_id=connector_id,
        job_id=job_id,
        dispatch_context=dispatch_context if isinstance(dispatch_context, dict) else None,
    )

    from backend.core.observability.domain_metrics import observe_connector_sync

    observe_connector_sync(
        connector_type,
        outcome=sync_outcome,
        duration_seconds=time.perf_counter() - started_at,
        result=sync_result,
    )

    if sync_outcome in {"success", "partial_failure"}:
        try:
            from backend.modules.managed_pipelines import (
                dispatch_pipeline_triggers_for_connector_completion,
            )

            with get_session() as session:
                dispatch_pipeline_triggers_for_connector_completion(
                    session,
                    connector_id=connector_id,
                    job_id=job_id,
                )
                session.commit()
        except Exception:
            logger.exception(
                "Failed to dispatch managed pipeline connector-completion triggers "
                "for connector %s job %s",
                connector_id,
                job_id,
            )
    logger.info(
        "Connector sync %s complete: %d processed, %d skipped, %d failed",
        job_id,
        sync_result.processed,
        sync_result.skipped,
        sync_result.failed,
    )
