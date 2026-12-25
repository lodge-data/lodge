"""Queue, read and cancel model bundle jobs on behalf of the person who asked for them."""

from __future__ import annotations

import logging
import uuid
from datetime import datetime
from typing import Any

from pydantic import BaseModel
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.base import utcnow
from backend.models.file_asset import FileAsset
from backend.models.modeling.bundle_jobs import MODEL_BUNDLE_JOB_STATUSES, ModelBundleJob
from backend.models.modeling.lifecycle import ModelAsset, ModelVersion
from backend.modules.modeling.bundle_archive import BundleError, bundle_format
from backend.modules.modeling.bundle_job_kind import (
    MODEL_BUNDLE_JOB_MAX_DURATION,
    dispatch_bundle_job,
)
from backend.modules.modeling.bundle_staging import check_bundle_model, check_bundle_size
from backend.modules.modeling.contracts import ModelVersionRead
from backend.modules.modeling.errors import ModelAdmissionError

logger = logging.getLogger(__name__)


class ModelBundleJobError(BaseModel):
    code: str
    message: str
    #: The HTTP status the same refusal had when the work ran inside the request.
    status: int


class ModelBundleJobRead(BaseModel):
    """A bundle job's state; poll it until ``status`` is succeeded, failed or cancelled."""

    id: uuid.UUID
    model_id: uuid.UUID
    operation: str
    status: str
    phase: str
    bytes_done: int
    bytes_total: int | None
    cancel_requested: bool
    error: ModelBundleJobError | None
    #: The version a registration or build created.
    model_version: ModelVersionRead | None
    #: The draft revision a start wrote.
    source_revision: int | None
    created_at: datetime
    completed_at: datetime | None


def registration_request(model: ModelAsset, file_asset: FileAsset) -> dict[str, Any]:
    """Admit registering ``file_asset``'s bundle; the inputs the job pins.

    The blob key is pinned so the job copies exactly the bytes the caller was allowed to read.
    """

    check_bundle_model(model)
    check_bundle_size(file_asset.size_bytes)
    try:
        bundle_format(file_asset.filename)
    except BundleError as exc:
        raise ModelAdmissionError("bundle_invalid", str(exc)) from exc
    return {
        "file_id": str(file_asset.id),
        "blob_key": file_asset.blob_key,
        "filename": file_asset.filename,
        "size_bytes": file_asset.size_bytes,
    }


def enqueue_bundle_job(
    session: Session,
    *,
    model: ModelAsset,
    operation: str,
    request: dict[str, Any],
    actor_id: uuid.UUID,
) -> ModelBundleJob:
    """Persist and offer a job; the caller has already admitted the request (commits)."""

    job = ModelBundleJob(
        tenant_id=model.tenant_id,
        project_id=model.project_id,
        project_branch_id=current_project_branch_id(),
        model_id=model.id,
        requested_by=actor_id,
        operation=operation,
        request=request,
        deadline_at=utcnow() + MODEL_BUNDLE_JOB_MAX_DURATION,
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    try:
        dispatch_bundle_job(run_id=job.id, project_branch_id=job.project_branch_id)
    except Exception:
        logger.exception("Could not offer model bundle job %s; recovery will retry", job.id)
    return job


def bundle_job_or_404(
    session: Session,
    *,
    model_id: uuid.UUID,
    job_id: uuid.UUID,
    actor_id: uuid.UUID,
    lock: bool = False,
) -> ModelBundleJob:
    statement = select(ModelBundleJob).where(
        ModelBundleJob.id == job_id, ModelBundleJob.model_id == model_id
    )
    if lock:
        statement = statement.with_for_update()
    job = session.exec(statement).one_or_none()
    if job is None or job.requested_by != actor_id:
        raise ModelAdmissionError(
            "bundle_job_not_found", "Model bundle job not found", status_code=404
        )
    return job


def cancel_bundle_job(session: Session, job: ModelBundleJob) -> ModelBundleJob:
    """Ask a job to stop (commits); a queued one ends now, a running one at its next read."""

    if job.status in MODEL_BUNDLE_JOB_STATUSES.active:
        job.cancel_requested_at = job.cancel_requested_at or utcnow()
        if job.status == "queued":
            job.status, job.phase, job.completed_at = "cancelled", "Cancelled", utcnow()
        session.add(job)
        session.commit()
        session.refresh(job)
    return job


def bundle_job_read(session: Session, job: ModelBundleJob) -> ModelBundleJobRead:
    result = job.result or {}
    version = None
    if result.get("model_version_id"):
        row = session.get(ModelVersion, uuid.UUID(result["model_version_id"]))
        version = ModelVersionRead.model_validate(row) if row is not None else None
    error = None
    if job.status == "failed":
        error = ModelBundleJobError(
            code=job.error_code or "bundle_job_failed",
            message=job.error or "The job failed",
            status=job.error_status or 500,
        )
    return ModelBundleJobRead(
        id=job.id,
        model_id=job.model_id,
        operation=job.operation,
        status=job.status,
        phase=job.phase,
        bytes_done=job.work_units_done,
        bytes_total=job.work_units_total,
        cancel_requested=job.cancel_requested_at is not None,
        error=error,
        model_version=version,
        source_revision=result.get("source_revision"),
        created_at=job.created_at,
        completed_at=job.completed_at,
    )


__all__ = [
    "ModelBundleJobError",
    "ModelBundleJobRead",
    "bundle_job_or_404",
    "bundle_job_read",
    "cancel_bundle_job",
    "enqueue_bundle_job",
    "registration_request",
]
