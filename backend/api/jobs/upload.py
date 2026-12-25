"""Job upload and listing routes."""

from __future__ import annotations

import logging
import os
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, Form, HTTPException, Query, UploadFile, status
from sqlalchemy import or_
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_access,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
    visible_project_ids,
)
from backend.api.jobs.access import require_job_viewer
from backend.api.jobs.runtime import (
    ALLOWED_MIME_TYPES,
    ALLOWED_UPLOAD_CATEGORIES,
    STAGING_TTL_SECONDS,
    get_jobs_redis,
)
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.core.ingestion.categories import classify
from backend.core.ingestion.filefilter import should_allow_file
from backend.core.project_branches.runtime import current_project_branch_argument
from backend.models.connectors.ingestion_jobs import IngestionJob, IngestionJobRead
from backend.modules.app_workspaces.compiler import JOB_TYPE as APP_BUILD_JOB_TYPE

router = APIRouter(prefix="/jobs", tags=["jobs"])
logger = logging.getLogger(__name__)


@router.post("/ingest", status_code=status.HTTP_202_ACCEPTED)
async def create_ingest_job(
    file: UploadFile,
    project_id: uuid.UUID = Form(...),
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Upload a file and enqueue it for async processing."""
    from backend.workers.ingest import process_upload

    filename = os.path.basename(file.filename or "unnamed")
    mime_type = (file.content_type or "application/octet-stream").lower()

    if (
        mime_type not in ALLOWED_MIME_TYPES
        and classify(mime_type, filename) not in ALLOWED_UPLOAD_CATEGORIES
    ):
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="File type not supported",
        )
    allowed, reason = should_allow_file(filename)
    if not allowed:
        logger.info("Job rejected for %s: %s", filename, reason)
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="File type not supported",
        )

    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.content")
        verify_project_capability(session, project_id, user, "asset.write.content")

    data = await file.read()
    if not data:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Uploaded file is empty",
        )
    if len(data) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"File too large (max {settings.max_upload_bytes // 1024 // 1024} MB)",
        )

    with get_session() as session:
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        job = IngestionJob(
            project_id=project_id,
            started_by=parse_actor(user),
            job_type="upload",
            total_files=1,
        )
        session.add(job)
        session.commit()
        session.refresh(job)
        job_id = job.id

    staging_key = f"upload:{job_id}"
    get_jobs_redis().setex(staging_key, STAGING_TTL_SECONDS, data)

    process_upload.send(
        job_id=str(job_id),
        staging_key=staging_key,
        filename=filename,
        mime_type=mime_type,
        project_branch_id=current_project_branch_argument(),
    )

    logger.info("Enqueued ingest job %s for %s", job_id, filename)
    return {"job_id": str(job_id), "status": "pending"}


@router.get("/{job_id}", response_model=IngestionJobRead)
def get_job(
    job_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> IngestionJobRead:
    """Get the status of an ingestion job."""
    with get_session() as session:
        job = session.get(IngestionJob, job_id)
        if job is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Job not found",
            )
        verify_project_access(session, job.project_id, user, capability="asset.read.metadata")
        require_job_viewer(job, user)
        return IngestionJobRead.model_validate(job)


@router.get("", response_model=list[IngestionJobRead])
def list_jobs(
    project_id: Optional[uuid.UUID] = Query(default=None),
    status_filter: Optional[str] = Query(default=None, alias="status"),
    source_file_id: Optional[uuid.UUID] = Query(default=None),
    limit: int = Query(default=20, le=100),
    user: AuthUser = Depends(get_current_user),
) -> list[IngestionJobRead]:
    """List ingestion jobs for the current user's projects."""
    with get_session() as session:
        project_ids = visible_project_ids(session, user)
        if not project_ids:
            return []
        query = select(IngestionJob).where(col(IngestionJob.project_id).in_(list(project_ids)))
        query = query.where(col(IngestionJob.job_type) != APP_BUILD_JOB_TYPE)
        query = query.where(
            or_(
                col(IngestionJob.job_type) != "file_promotion",
                col(IngestionJob.started_by)
                == (parse_actor(user) if user.principal_kind == "user" else None),
            )
        )

        if project_id is not None:
            verify_project_access(session, project_id, user, capability="asset.read.metadata")
            query = query.where(IngestionJob.project_id == project_id)
        if source_file_id is not None:
            from backend.api.files.common import file_or_404

            if project_id is None:
                raise HTTPException(400, "A project is required to find file processing")
            file = file_or_404(session, project_id, source_file_id)
            query = query.where(
                IngestionJob.job_type == "file_promotion",
                col(IngestionJob.result_details)["source_file_id"].as_string() == str(file.id),
            )
        if status_filter is not None:
            query = query.where(IngestionJob.status == status_filter)

        query = query.order_by(col(IngestionJob.created_at).desc()).limit(limit)

        jobs = session.exec(query).all()
        return [IngestionJobRead.model_validate(j) for j in jobs]
