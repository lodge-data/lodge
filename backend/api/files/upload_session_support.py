"""Owner, branch and progress checks shared by file upload endpoints."""

import uuid
from datetime import datetime, timezone

from fastapi import HTTPException, status
from sqlmodel import Session

from backend.core.ontology.branch_scope import current_project_branch_id, visible_scoped_row_or_none
from backend.models.file_upload_sessions import UPLOAD_SESSION_ABORTED, FileUploadSession

from .schemas import UploadSessionRead


def _session_read(upload: FileUploadSession) -> UploadSessionRead:
    context = upload.finalization_context or {}
    return UploadSessionRead(
        id=upload.id,
        status=upload.status,
        filename=upload.filename,
        content_type=upload.content_type,
        size_bytes=upload.size_bytes,
        chunk_bytes=upload.chunk_bytes,
        received_bytes=upload.received_bytes,
        next_chunk_index=upload.received_chunks,
        file_id=upload.file_id,
        phase=upload.phase,
        processed_bytes=max(0, upload.work_units_done - context.get("progress_offset", 0)),
        error_message=upload.error_message,
        expires_at=upload.expires_at,
        created_at=upload.created_at,
        completed_file=(upload.finalization_context or {}).get("completed_file"),
    )


def _owned_session_or_404(
    session: Session,
    project_id: uuid.UUID,
    session_id: uuid.UUID,
    actor_id: uuid.UUID,
) -> FileUploadSession:
    """Load one upload session the caller opened, in their branch scope.

    A session belongs to the person who opened it. Project write access
    alone is not enough to append to, finish, or cancel someone else's
    upload: a second writer could otherwise splice their own bytes into
    a file that lands as the opener's direct upload, or complete it and
    take it over. Anyone else gets the same 404 as an unknown id, so a
    session id is not an oracle for whether an upload exists.
    """
    upload = visible_scoped_row_or_none(session, FileUploadSession, session_id)
    if upload is None or upload.project_id != project_id or upload.created_by != actor_id:
        raise HTTPException(status_code=404, detail="Upload session not found")
    return upload


def _locked_session_or_404(
    session: Session,
    project_id: uuid.UUID,
    session_id: uuid.UUID,
    actor_id: uuid.UUID,
) -> FileUploadSession:
    """Load the caller's upload session for writing.

    The branch-aware, owner-checked lookup is the visibility boundary;
    the row lock that follows is the concurrency one. Two chunk requests
    for the same session can be served by different API replicas at the
    same moment, and both would otherwise read the same cursor and write
    the same part index over each other.
    """
    upload = _owned_session_or_404(session, project_id, session_id, actor_id)
    session.refresh(upload, with_for_update=True)
    if upload.project_branch_id != current_project_branch_id():
        # A session belongs to the branch it was opened on. Finishing it
        # from another branch would land the file somewhere the operator
        # did not start the upload.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Upload session belongs to another branch",
        )
    return upload


def _reject_unusable(upload: FileUploadSession) -> None:
    if upload.status == UPLOAD_SESSION_ABORTED:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Upload was cancelled")
    if upload.expires_at <= datetime.now(timezone.utc):
        raise HTTPException(status_code=status.HTTP_410_GONE, detail="Upload session expired")
