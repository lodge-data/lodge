"""Connector sync history shared by the project route and the admin hub."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any, Optional, cast

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select as sa_select
from sqlalchemy.orm import defer
from sqlmodel import col

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    get_visible_or_404,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.core.jobs.failure_codes import ERROR_CODE_KEY, known_failure_code
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import IngestionJob

router = APIRouter()


class ConnectorSyncJob(BaseModel):
    job_id: uuid.UUID
    status: str
    started_at: Optional[datetime]
    completed_at: Optional[datetime]
    duration_seconds: Optional[float]
    total_files: int
    processed_files: int
    skipped_files: int
    failed_files: int
    error_message: Optional[str]
    # The fixable cause of a failed sync (``ai_not_configured``).
    error_code: Optional[str] = None

    @classmethod
    def from_job(cls, job: IngestionJob, error_code: Optional[str], **extra: Any) -> Any:
        return cls(
            job_id=job.id,
            status=job.status,
            started_at=job.started_at,
            completed_at=job.completed_at,
            duration_seconds=(
                (job.completed_at - job.started_at).total_seconds()
                if job.started_at and job.completed_at
                else None
            ),
            total_files=job.total_files,
            processed_files=job.processed_files,
            skipped_files=job.skipped_files,
            failed_files=job.failed_files,
            error_message=job.error_message,
            error_code=known_failure_code(error_code) if job.status == "failed" else None,
            **extra,
        )


def recent_connector_sync_jobs(
    session, connector_id: uuid.UUID, limit: int
) -> list[tuple[IngestionJob, Optional[str]]]:
    """The connector's most recent IngestionJob rows, newest first, with each
    row's stored ``error_code``.

    The per-file ``result_details`` payload can be large and neither caller
    reads it, so it is deferred and only its ``error_code`` key is selected.
    """
    stored_code = cast(Any, IngestionJob.result_details)[ERROR_CODE_KEY].astext
    rows = session.execute(
        sa_select(IngestionJob, stored_code)
        .options(defer(IngestionJob.result_details))  # type: ignore[arg-type]
        .where(col(IngestionJob.connector_id) == connector_id)
        .order_by(col(IngestionJob.created_at).desc())
        .limit(limit)
    ).all()
    return [(job, code) for job, code in rows]


@router.get("/{connector_id}/sync-runs", response_model=list[ConnectorSyncJob])
def list_connector_sync_jobs(
    connector_id: uuid.UUID,
    limit: int = Query(default=10, ge=1, le=25),
    user: AuthUser = Depends(get_current_user),
) -> list[ConnectorSyncJob]:
    """Recent sync jobs for one connector, newest first.

    Every sync a pipeline run started for this connection appears here with
    its status, file counts, and error text. The pipeline runs themselves are
    read from the pipeline run endpoints, which apply per-definition audience
    rules.
    """
    with get_session() as session:
        connector = get_visible_or_404(
            session, ConnectorConfig, connector_id, detail="Connector not found"
        )
        verify_project_capability(
            session,
            connector.project_id,
            user,
            "connector.read",
            detail="Connector not found",
        )
        verify_project_export_controls(
            session,
            connector.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        rows = recent_connector_sync_jobs(session, connector.id, limit)
        return [ConnectorSyncJob.from_job(job, code) for job, code in rows]
