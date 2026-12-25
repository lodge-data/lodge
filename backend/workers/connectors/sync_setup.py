"""Connector sync setup helpers for the ingestion worker."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from backend.models.connectors.ingestion_jobs import IngestionJob

logger = logging.getLogger(__name__)


@dataclass
class ConnectorSyncSetupResult:
    connector_type: str = "unknown"
    should_return: bool = False
    preserve_dispatch_lock: bool = False
    project_id: uuid.UUID | None = None
    connector_snapshot: Any | None = None
    credentials: Any = None
    connector_config_json: dict[str, Any] = field(default_factory=dict)
    started_by: uuid.UUID | None = None
    prior_processed_files: int = 0
    prior_skipped_files: int = 0
    prior_failed_files: int = 0
    prior_total_files: int = 0
    dispatch_context: dict | None = None
    reprocess: bool = False
    cumulative_processed_document_ids: set[uuid.UUID] = field(default_factory=set)


def load_connector_sync_setup(
    *,
    job_id: uuid.UUID,
    connector_id: uuid.UUID,
    sync_started_at: float,
    get_session: Callable[[], Any],
    update_job: Callable[..., None],
    release_dispatch_lock_now: Callable[[], None],
    retry_token: str | None,
) -> ConnectorSyncSetupResult:
    """Load DB-backed connector sync context and apply pre-run gates."""

    from backend.core.connectors.security.accounts import load_connector_credentials
    from backend.models.connectors.configs import ConnectorConfig

    with get_session() as session:
        job = session.get(IngestionJob, job_id)
        if job is None or job.connector_id != connector_id:
            logger.error(
                "Connector sync job ownership mismatch: connector=%s job=%s",
                connector_id,
                job_id,
            )
            return ConnectorSyncSetupResult(should_return=True)
        if job.status == "cancelled":
            logger.info(
                "Skipping cancelled connector sync job before start: connector=%s job=%s",
                connector_id,
                job_id,
            )
            release_dispatch_lock_now()
            return ConnectorSyncSetupResult(should_return=True)
        if job.status in {"complete", "failed"}:
            logger.info(
                "Skipping terminal connector sync job before start: connector=%s job=%s status=%s",
                connector_id,
                job_id,
                job.status,
            )
            release_dispatch_lock_now()
            return ConnectorSyncSetupResult(should_return=True)
        details = job.result_details
        retry_phase = (
            isinstance(details, dict) and details.get("phase") == "retrying_transient_failure"
        )
        if retry_token is not None or retry_phase:
            from backend.core.connectors.jobs.retries import claim_retry_invocation

            if not claim_retry_invocation(
                session,
                job_id=job_id,
                retry_token=retry_token,
            ):
                logger.info(
                    "Skipping stale or premature connector retry: connector=%s job=%s",
                    connector_id,
                    job_id,
                )
                return ConnectorSyncSetupResult(
                    should_return=True,
                    preserve_dispatch_lock=True,
                )
            job = session.get(IngestionJob, job_id)
            assert job is not None

        connector = session.get(ConnectorConfig, connector_id)
        if connector is None:
            logger.error("Connector %s not found", connector_id)
            from backend.core.observability.domain_metrics import (
                observe_connector_sync_error,
            )

            observe_connector_sync_error(
                "unknown",
                error_kind="connector_not_found",
                terminal=True,
                duration_seconds=time.perf_counter() - sync_started_at,
            )
            update_job(job_id, status="failed", error_message="Connector not found")
            return ConnectorSyncSetupResult(should_return=True)

        project_id = connector.project_id
        connector_type = connector.connector_type

        from backend.core.policies.project_policy import (
            ProjectPolicyError,
            ProjectPolicyOperation,
            enforce_project_policy,
        )

        try:
            enforce_project_policy(
                session,
                project_id=project_id,
                operation=ProjectPolicyOperation.IRB_ACTIVE_CHECK,
            )
        except ProjectPolicyError as exc:
            logger.warning("Connector sync %s aborted -- IRB gate: %s", connector_id, exc)
            from backend.core.observability.domain_metrics import (
                observe_connector_sync_error,
            )

            observe_connector_sync_error(
                connector_type,
                error_kind="irb_blocked",
                terminal=True,
                duration_seconds=time.perf_counter() - sync_started_at,
            )
            update_job(
                job_id,
                status="failed",
                error_message=f"IRB gate blocked sync: {exc}",
            )
            return ConnectorSyncSetupResult(
                connector_type=connector_type,
                should_return=True,
            )

        connector_config_json = dict(connector.config_json or {})

        connector_snapshot = connector
        job = session.get(IngestionJob, job_id)
        started_by = job.started_by if job else None
        prior_processed_files = int(job.processed_files or 0) if job else 0
        prior_skipped_files = int(job.skipped_files or 0) if job else 0
        prior_failed_files = int(job.failed_files or 0) if job else 0
        prior_total_files = int(job.total_files or 0) if job else 0
        job_details = job.result_details if job else {}
        cumulative_processed_document_ids: set[uuid.UUID] = set()
        dispatch_context = None
        reprocess = False
        if isinstance(job_details, dict):
            reprocess = job_details.get("reprocess") is True
            raw_dispatch_context = job_details.get("dispatch_context")
            if isinstance(raw_dispatch_context, dict):
                dispatch_context = raw_dispatch_context
            overrides = job_details.get("connector_config_overrides")
            if isinstance(overrides, dict):
                connector_config_json.update(overrides)
            raw_processed_document_ids = job_details.get("processed_document_ids")
            if isinstance(raw_processed_document_ids, list):
                for raw_document_id in raw_processed_document_ids:
                    try:
                        cumulative_processed_document_ids.add(uuid.UUID(str(raw_document_id)))
                    except (TypeError, ValueError):
                        continue

        credentials = load_connector_credentials(
            session,
            connector,
            actor_id=started_by,
            background=bool((job.result_details or {}).get("connection_background"))
            or started_by is None,
            config=connector_config_json,
        )
        session.expunge(connector)
        connector_snapshot.config_json = connector_config_json

    if connector_snapshot.account_id is not None:
        from backend.core.connectors.oauth.account_tokens import learn_account_identity

        learn_account_identity(get_session, connector_snapshot.account_id)

    return ConnectorSyncSetupResult(
        connector_type=connector_type,
        project_id=project_id,
        connector_snapshot=connector_snapshot,
        credentials=credentials,
        connector_config_json=connector_config_json,
        started_by=started_by,
        prior_processed_files=prior_processed_files,
        prior_skipped_files=prior_skipped_files,
        prior_failed_files=prior_failed_files,
        prior_total_files=prior_total_files,
        dispatch_context=dispatch_context,
        reprocess=reprocess,
        cumulative_processed_document_ids=cumulative_processed_document_ids,
    )
