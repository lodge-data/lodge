"""Queue whole-file checks without keeping an HTTP request open."""

import uuid
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.auth.file_creation import verify_file_creation
from backend.core.project_branches.runtime import current_project_branch_argument
from backend.models.base import utcnow
from backend.modules.library.destinations import DestinationUnavailable, capture_request_destination

from .schemas import UploadLimits, UploadSessionRead
from .upload_session_support import _locked_session_or_404, _reject_unusable, _session_read

router = APIRouter()


@router.get("/upload/limits", response_model=UploadLimits)
def upload_limits(
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, int]:
    from backend.config import settings
    from backend.core.security.malware import max_scannable_upload_bytes

    with get_session() as session:
        verify_file_creation(session, project_id, user)
        verify_project_irb_active(
            session, project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
    return {
        "max_file_bytes": max_scannable_upload_bytes(settings.max_chunked_upload_bytes),
        "chunk_bytes": settings.upload_chunk_bytes,
        "direct_upload_bytes": min(settings.max_upload_bytes, settings.upload_chunk_bytes),
        "session_ttl_seconds": settings.upload_session_ttl_hours * 3600,
    }


@router.post(
    "/upload/sessions/{session_id}/finalize",
    response_model=UploadSessionRead,
    status_code=status.HTTP_202_ACCEPTED,
)
def finalize_upload(
    project_id: uuid.UUID,
    session_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> UploadSessionRead:
    from backend.workers.documents.file_upload import finalize_file_upload

    if user.principal_kind != "user":
        raise HTTPException(403, "Personal file uploads require a user-owned credential")
    with get_session() as session:
        verify_file_creation(session, project_id, user)
        verify_project_irb_active(
            session, project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        upload = _locked_session_or_404(session, project_id, session_id, parse_actor(user))
        if upload.status in {"finalizing", "checking", "stalled", "completed"}:
            return _session_read(upload)
        _reject_unusable(upload)
        if upload.received_bytes != upload.size_bytes:
            raise HTTPException(409, "Upload has not received the complete file")
        try:
            destination = capture_request_destination(session, project_id, user)
        except DestinationUnavailable as exc:
            raise HTTPException(404, str(exc)) from exc
        upload.status = "finalizing"
        upload.phase = "Waiting to check file safety"
        upload.finalization_context = {
            "destination": destination.as_payload(),
            "api_key_id": str(user.api_key_id) if user.api_key_id else None,
        }
        upload.error_message = None
        upload.cancel_requested_at = None
        upload.deadline_at = utcnow() + timedelta(hours=4)
        upload.expires_at = max(upload.expires_at, upload.deadline_at + timedelta(hours=1))
        upload.attempt_count = 0
        upload.work_units_done = 0
        upload.work_units_total = 2 * upload.size_bytes
        session.add(upload)
        session.commit()
        result = _session_read(upload)
    try:
        finalize_file_upload.send(str(session_id), current_project_branch_argument())
    except Exception as exc:
        # The committed queue record is the recovery source of truth. A lost
        # broker offer leaves every uploaded part available for that recovery.
        raise HTTPException(503, "File received; safety checks are waiting for a worker") from exc
    return result
