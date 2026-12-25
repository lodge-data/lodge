"""Bounded verification of stored parts before a client resumes a selected file."""

import uuid
from hashlib import sha256

from fastapi import APIRouter, Depends, Query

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
from backend.core.files.staged_uploads import staged_part_key
from backend.modules.object_storage import get_object_storage, project_storage_scope

from .schemas import UploadChecksums
from .upload_session_support import _owned_session_or_404, _reject_unusable

router = APIRouter()


@router.get("/upload/sessions/{session_id}/checksums", response_model=UploadChecksums)
def upload_checksums(
    project_id: uuid.UUID,
    session_id: uuid.UUID,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=8, ge=1, le=8),
    user: AuthUser = Depends(get_current_user),
) -> list[str]:
    with get_session() as session:
        verify_file_creation(session, project_id, user)
        verify_project_irb_active(
            session, project_id, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        verify_project_export_controls(
            session, project_id, user, operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT
        )
        upload = _owned_session_or_404(session, project_id, session_id, parse_actor(user))
        _reject_unusable(upload)
        storage = get_object_storage()
        with project_storage_scope(upload.tenant_id, project_id):
            return [
                sha256(
                    storage.get(
                        staged_part_key(project_id=project_id, session_id=session_id, index=index)
                    )
                ).hexdigest()
                for index in range(offset, min(offset + limit, upload.received_chunks))
            ]
