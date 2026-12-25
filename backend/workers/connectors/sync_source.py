"""Connector sync source startup helpers for the ingestion worker."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ConnectorSyncSourceStart:
    source: Any
    streams: list[Any]
    pipeline: Any
    loop: Any


def start_connector_sync_source(
    *,
    job_id: uuid.UUID,
    connector_snapshot: Any,
    credentials: Any,
    connector_config_json: dict,
    dispatch_context: dict | None,
    get_session: Callable[[], Any],
    get_pipeline: Callable[[], Any],
    get_loop: Callable[[], Any],
    update_job: Callable[..., None],
    update_pipeline_connector_progress: Callable[..., None],
    pipeline_source_progress_reporter: Callable[..., Any],
) -> ConnectorSyncSourceStart:
    """Mark the job running and initialize the connector source runtime."""

    from backend.core.connectors.sources import SourceRegistry

    update_job(
        job_id,
        status="running",
        started_at=datetime.now(timezone.utc),
        result_details={
            "phase": "starting",
            "phase_label": "Starting connector",
            "status_message": None,
        },
    )
    update_pipeline_connector_progress(
        job_id=job_id,
        dispatch_context=dispatch_context,
        counts={
            "total_files": 0,
            "processed_files": 0,
            "skipped_files": 0,
            "failed_files": 0,
            "status_message": None,
        },
        phase="starting",
        phase_label="Starting connector",
        message=f"Starting {connector_snapshot.connector_type} sync",
    )

    source_cls = SourceRegistry.get(connector_snapshot.connector_type)
    source = source_cls(credentials=credentials, config=connector_config_json)
    source.bind_runtime(session_factory=get_session, connector=connector_snapshot)
    bind_sync_job = getattr(source, "bind_sync_job", None)
    if callable(bind_sync_job):
        bind_sync_job(job_id)
    set_runtime_context = getattr(source, "set_runtime_context", None)
    if callable(set_runtime_context):
        set_runtime_context(dispatch_context)
    set_progress_reporter = getattr(source, "set_progress_reporter", None)
    if callable(set_progress_reporter):
        pipeline_reporter = pipeline_source_progress_reporter(
            job_id=job_id,
            dispatch_context=dispatch_context,
        )

        def report_source_progress(event: dict[str, Any]) -> None:
            if not isinstance(event, dict):
                return
            phase = event.get("phase")
            phase_label = event.get("phase_label")
            details: dict[str, Any] = {}
            if isinstance(phase, str) and phase.strip():
                details["phase"] = phase.strip()
            if isinstance(phase_label, str) and phase_label.strip():
                details["phase_label"] = phase_label.strip()
            message = event.get("message")
            if isinstance(message, str) and message.strip():
                details["status_message"] = message.strip()
            raw_counts = event.get("counts")
            if isinstance(raw_counts, dict):
                for key in (
                    "provider",
                    "provider_status_code",
                    "provider_endpoint",
                    "provider_retry_attempt",
                    "provider_retry_max_attempts",
                    "provider_retry_delay_seconds",
                ):
                    if key in raw_counts:
                        details[key] = raw_counts[key]
            if details:
                try:
                    update_job(job_id, result_details=details)
                except Exception:
                    logger.debug(
                        "Failed to persist source progress for connector job %s",
                        job_id,
                        exc_info=True,
                    )
            pipeline_reporter(event)

        set_progress_reporter(report_source_progress)
    streams = source.streams()
    if not streams:
        raise RuntimeError(f"Source {connector_snapshot.connector_type!r} returned zero streams")

    return ConnectorSyncSourceStart(
        source=source,
        streams=streams,
        pipeline=get_pipeline(),
        loop=get_loop(),
    )
