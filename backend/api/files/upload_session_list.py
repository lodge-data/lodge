"""The caller's unfinished uploads, so a client that lost its session id can resume."""

import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Query
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import get_session, parse_actor
from backend.core.auth.base import AuthUser
from backend.core.auth.file_creation import verify_file_creation
from backend.core.ontology.branch_scope import exact_branch_scope_clause
from backend.models.file_upload_sessions import (
    UPLOAD_SESSION_ABORTED,
    UPLOAD_SESSION_COMPLETED,
    FileUploadSession,
)

from .schemas import UploadSessionRead
from .upload_session_support import _session_read

router = APIRouter()


@router.get("/upload/sessions", response_model=list[UploadSessionRead])
def list_upload_sessions(
    project_id: uuid.UUID,
    limit: int = Query(default=20, ge=1, le=50),
    user: AuthUser = Depends(get_current_user),
) -> list[UploadSessionRead]:
    """The caller's own uploads in this branch that are not finished, cancelled or expired.

    A browser that reloads mid-upload keeps the bytes it sent on the server but loses
    the session id. Listing only the caller's sessions, newest first, lets it offer to
    resume when the same file is chosen again; nobody else's uploads are visible.
    """
    with get_session() as session:
        verify_file_creation(session, project_id, user)
        rows = session.exec(
            select(FileUploadSession)
            .where(
                FileUploadSession.project_id == project_id,
                FileUploadSession.created_by == parse_actor(user),
                col(FileUploadSession.status).not_in(
                    [UPLOAD_SESSION_COMPLETED, UPLOAD_SESSION_ABORTED]
                ),
                FileUploadSession.expires_at > datetime.now(timezone.utc),
                exact_branch_scope_clause(FileUploadSession),
            )
            .order_by(col(FileUploadSession.created_at).desc())
            .limit(limit)
        ).all()
        return [_session_read(upload) for upload in rows]
