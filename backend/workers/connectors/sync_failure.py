"""Connector sync failure handling for the ingestion worker."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

from backend.core.jobs.failure_codes import ERROR_CODE_KEY, failure_code
from backend.workers.connectors.branch_state import writable_connector
from backend.workers.connectors.finished_jobs import (
    provider_retry_not_before,
    release_finished_job_events,
)

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ConnectorSyncFailureHandlingResult:
    """Outcome controls for the outer connector-sync actor."""

    keep_dispatch_lock_for_retry: bool = False
    should_return: bool = False


def handle_connector_sync_failure(
    *,
    exc: Exception,
    job_id: uuid.UUID,
    connector_id: uuid.UUID,
    source: Any,
    connector_type: str,
    sync_started_at: float,
    transient_failure_escalation_threshold: int,
    get_session: Callable[[], Any],
    update_job: Callable[..., None],
    job_result_details: Callable[[uuid.UUID], dict],
    job_progress_counts: Callable[[uuid.UUID], dict[str, int]],
    update_pipeline_connector_progress: Callable[..., None],
    release_dispatch_lock_now: Callable[[], None],
    advance_pipeline_for_connector_job: Callable[..., None],
    enqueue_retry: Callable[[tuple[str, str, str], int], None],
    connector_job_retry_delay_seconds: Callable[..., float],
    counts_toward_escalation: bool = True,
) -> ConnectorSyncFailureHandlingResult:
    """Classify a connector sync exception and persist retry/failure state.

    ``counts_toward_escalation=False`` marks an interruption caused by the
    platform rather than the connector (a worker shutdown during a deploy):
    the resume is enqueued without consuming a transient-retry attempt and
    without the attempt cap, so a long sync survives any number of deploys.
    """

    from backend.core.connectors.jobs.dispatch import categorize_connector_error
    from backend.core.connectors.sources import ConnectorError
    from backend.core.connectors.sources.errors import (
        MAX_ERROR_MESSAGE_LEN,
        ConnectorErrorKind,
        redact_secrets,
        truncate_error_message,
    )
    from backend.core.connectors.sources.registry import SourceRegistryError
    from backend.core.observability.domain_metrics import (
        observe_connector_sync_error,
    )

    logger.warning(
        "Connector sync job %s failed: %s: %s",
        job_id,
        type(exc).__name__,
        str(exc),
        exc_info=True,
    )
    # Code-path errors are terminal by definition; retry churn cannot fix an
    # unimplemented stream mode or an unregistered connector type.
    if isinstance(exc, NotImplementedError):
        error = ConnectorError.from_kind(
            ConnectorErrorKind.NOT_IMPLEMENTED,
            message=truncate_error_message(exc),
        )
    elif isinstance(exc, SourceRegistryError):
        error = ConnectorError.from_kind(
            ConnectorErrorKind.UNKNOWN_CONNECTOR_TYPE,
            message=truncate_error_message(exc),
        )
    else:
        error = categorize_connector_error(exc, source=source)
    kind = error.kind
    is_terminal = error.is_terminal

    observe_connector_sync_error(
        connector_type,
        error_kind=kind,
        terminal=is_terminal,
        duration_seconds=time.perf_counter() - sync_started_at,
    )
    message_body = (
        error.message if error.message else f"{type(exc).__name__}: {str(exc) or '(no message)'}"
    )
    composed_error_message = (
        f"Connector sync failed: {kind} -- {redact_secrets(message_body)[:MAX_ERROR_MESSAGE_LEN]}"
    )
    prior_result_details = job_result_details(job_id)
    dispatch_context = prior_result_details.get("dispatch_context")
    failure_result_details = dict(prior_result_details)
    failure_result_details.update(
        {
            "error_kind": kind,
            "error_terminal": is_terminal,
            # Set on every failure, so a code from an earlier attempt never
            # outlives a later failure with a different cause.
            ERROR_CODE_KEY: failure_code(exc),
        }
    )
    from backend.core.connectors.security.crypto import encrypt_credentials

    failure_details = getattr(exc, "failure_details", None)
    diagnostics = getattr(exc, "diagnostics", None)
    if callable(failure_details) and callable(diagnostics):
        # Provider errors name their readable support reference and status.
        # Job metadata readers must not receive record data from malformed
        # responses, so the complete diagnostics are stored encrypted for
        # operators to decrypt for support.
        key, readable = failure_details()
        failure_result_details[key] = {
            **readable,
            "diagnostics_encrypted": encrypt_credentials(diagnostics()),
        }
    if not is_terminal:
        # Platform interruptions neither consume an attempt nor hit the cap;
        # everything else advances the counter and can escalate to terminal.
        prior_attempts = int(prior_result_details.get("transient_retry_attempts") or 0)
        max_retry_attempts = transient_failure_escalation_threshold
        if counts_toward_escalation:
            retry_attempt = prior_attempts + 1
            should_retry = retry_attempt <= max_retry_attempts
        else:
            retry_attempt = prior_attempts
            should_retry = True
        if should_retry:
            from backend.core.connectors.jobs.retries import retry_not_before

            delay_seconds = connector_job_retry_delay_seconds(
                retry_attempt=retry_attempt,
                retry_after=error.retry_after,
            )
            retry_token = str(uuid.uuid4())
            retry_due_at = retry_not_before(
                now=datetime.now(timezone.utc),
                delay_seconds=delay_seconds,
            )
            if counts_toward_escalation:
                retry_message = (
                    f"Transient {kind} error; retrying attempt "
                    f"{retry_attempt} of {max_retry_attempts} in {int(delay_seconds)}s"
                )
                retry_log_suffix = ""
            else:
                retry_message = (
                    f"Sync interrupted by a worker restart; resuming in {int(delay_seconds)}s"
                )
                retry_log_suffix = " (worker restart, not escalated)"
            retry_result_details = dict(failure_result_details)
            retry_result_details.update(
                {
                    "phase": "retrying_transient_failure",
                    "phase_label": "Retrying connector after transient failure",
                    "transient_retry_attempts": retry_attempt,
                    "transient_retry_max_attempts": max_retry_attempts,
                    "transient_retry_delay_seconds": delay_seconds,
                    "transient_retry_not_before": retry_due_at.isoformat(),
                    "transient_retry_token": retry_token,
                    "last_transient_error": composed_error_message,
                }
            )
            progress_counts = job_progress_counts(job_id)
            update_job(
                job_id,
                status="running",
                total_files=0,
                processed_files=0,
                skipped_files=0,
                failed_files=0,
                error_message=None,
                result_details=retry_result_details or None,
            )
            update_pipeline_connector_progress(
                job_id=job_id,
                dispatch_context=(dispatch_context if isinstance(dispatch_context, dict) else None),
                counts=progress_counts,
                phase="retrying_transient_failure",
                phase_label="Retrying connector after transient failure",
                message=retry_message,
                recent_errors=[composed_error_message],
            )
            try:
                enqueue_retry(
                    (str(job_id), str(connector_id), retry_token),
                    int(delay_seconds * 1000),
                )
            except Exception:
                logger.exception(
                    "Failed to enqueue transient retry for connector sync job %s",
                    job_id,
                )
                update_job(job_id, result_details={"retry_enqueue_failed": True})
            else:
                logger.info(
                    "Connector sync job %s hit transient %s; retrying attempt %d/%d in %.1fs%s",
                    job_id,
                    kind,
                    retry_attempt,
                    max_retry_attempts,
                    delay_seconds,
                    retry_log_suffix,
                )
            return ConnectorSyncFailureHandlingResult(
                keep_dispatch_lock_for_retry=True,
                should_return=True,
            )

    update_job(
        job_id,
        status="failed",
        completed_at=datetime.now(timezone.utc),
        error_message=composed_error_message,
        result_details=failure_result_details or None,
    )
    release_dispatch_lock_now()
    advance_pipeline_for_connector_job(
        connector_id=connector_id,
        job_id=job_id,
        dispatch_context=dispatch_context if isinstance(dispatch_context, dict) else None,
    )
    try:
        with get_session() as session:
            connector = writable_connector(session, connector_id)
            if connector:
                now = datetime.now(timezone.utc)
                connector.last_error_at = now
                connector.last_error_kind = kind
                if is_terminal:
                    connector.status = "error"
                    connector.consecutive_failures = max(
                        1,
                        connector.consecutive_failures + 1,
                    )
                else:
                    connector.consecutive_failures += 1
                    connector.retry_not_before = provider_retry_not_before(now, error)
                    if connector.consecutive_failures >= transient_failure_escalation_threshold:
                        connector.status = "error"
                session.add(connector)
                release_finished_job_events(session, job_id)
                session.commit()
    except Exception:
        logger.exception(
            "Failed to record connector error state for %s",
            connector_id,
        )
    return ConnectorSyncFailureHandlingResult()
