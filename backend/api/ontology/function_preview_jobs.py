"""Status and cancellation for durable function previews."""

from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Response
from sqlalchemy import select

from backend.api.auth.tenant_capabilities import require_project_confined_tenant_capability
from backend.api.deps import get_session, parse_actor, verify_project_access
from backend.api.ontology.function_schemas import FunctionDryRunManifest, FunctionDryRunRequest
from backend.api.response_docs import OpenResponse, documented
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.automation import Function
from backend.models.base import utcnow
from backend.models.function_previews import FunctionPreviewRun
from backend.modules.managed_pipelines.function_policy import _missing_package_approvals

logger = logging.getLogger(__name__)
router = APIRouter()


class FunctionPreviewStatus(OpenResponse):
    id: uuid.UUID
    function_id: uuid.UUID
    status: str
    phase: str
    error: str | None
    cancel_requested: bool
    manifest: FunctionDryRunManifest | None


def preview_read(job: FunctionPreviewRun) -> dict[str, Any]:
    return {
        "id": str(job.id),
        "function_id": str(job.function_id),
        "status": job.status,
        "phase": job.phase,
        "error": job.error,
        "cancel_requested": job.cancel_requested_at is not None,
        "manifest": job.result,
    }


def enqueue_preview(
    session, project, function: Function, body, user: AuthUser
) -> FunctionPreviewRun:
    if function.archived_at is not None:
        raise HTTPException(status_code=409, detail="function is archived")
    missing = _missing_package_approvals(session, project, function.package_requirements)
    if missing:
        raise HTTPException(
            status_code=409,
            detail="function requires project package approval for: " + ", ".join(missing),
        )
    job = FunctionPreviewRun(
        project_id=project.id,
        tenant_id=project.tenant_id,
        project_branch_id=current_project_branch_id(),
        function_id=function.id,
        requested_by=parse_actor(user),
        source_code=body.source_code if body.source_code is not None else function.source_code,
        function_snapshot=function.model_dump(mode="json"),
        settings=body.settings,
        inputs=body.inputs,
        deadline_at=utcnow() + timedelta(minutes=15),
    )
    session.add(job)
    session.commit()
    session.refresh(job)
    try:
        from backend.modules.managed_pipelines.function_preview_run_kind import dispatch_preview

        dispatch_preview(run_id=job.id, project_branch_id=job.project_branch_id)
    except Exception:
        logger.exception("Could not offer function preview %s; recovery will retry", job.id)
    return job


@router.post(
    "/functions/{function_id}/dry-run-jobs",
    status_code=202,
    response_model=documented(FunctionPreviewStatus),
)
def start_function_preview_job(
    function_id: uuid.UUID,
    body: FunctionDryRunRequest,
    response: Response,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.ontology.manage")),
) -> dict[str, Any]:
    with get_session() as session:
        function = session.get(Function, function_id)
        if function is None:
            raise HTTPException(status_code=404, detail="Function not found")
        project = verify_project_access(
            session, function.project_id, user, capability="pipeline.read"
        )
        job = enqueue_preview(session, project, function, body, user)
        response.headers["Location"] = (
            f"/api/ontology/functions/{function.id}/dry-run-jobs/{job.id}"
        )
        return preview_read(job)


def _load(session, function_id, job_id, user, *, lock=False):
    statement = select(FunctionPreviewRun).where(
        FunctionPreviewRun.id == job_id, FunctionPreviewRun.function_id == function_id
    )
    if lock:
        statement = statement.with_for_update()
    job = session.execute(statement).scalar_one_or_none()
    if job is None or job.requested_by != parse_actor(user):
        raise HTTPException(status_code=404, detail="Function preview not found")
    return job


@router.get(
    "/functions/{function_id}/dry-run-jobs/{job_id}",
    response_model=documented(FunctionPreviewStatus),
)
def get_function_preview_job(
    function_id: uuid.UUID,
    job_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.ontology.manage")),
) -> dict[str, Any]:
    with get_session() as session:
        job = _load(session, function_id, job_id, user)
        verify_project_access(session, job.project_id, user, capability="pipeline.read")
        return preview_read(job)


@router.post(
    "/functions/{function_id}/dry-run-jobs/{job_id}/cancel",
    response_model=documented(FunctionPreviewStatus),
)
def cancel_function_preview_job(
    function_id: uuid.UUID,
    job_id: uuid.UUID,
    user: AuthUser = Depends(require_project_confined_tenant_capability("tenant.ontology.manage")),
) -> dict[str, Any]:
    with get_session() as session:
        job = _load(session, function_id, job_id, user, lock=True)
        verify_project_access(session, job.project_id, user, capability="pipeline.read")
        if job.status in {"queued", "running", "stalled"}:
            job.cancel_requested_at = job.cancel_requested_at or utcnow()
            if job.status == "queued":
                job.status, job.phase, job.completed_at = "cancelled", "Cancelled", utcnow()
            session.add(job)
            session.commit()
            session.refresh(job)
        return preview_read(job)
