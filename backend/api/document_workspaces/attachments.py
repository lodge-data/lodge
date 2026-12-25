"""Document workspace attachment and export endpoints."""

from __future__ import annotations

import os
import uuid
from typing import Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.document_workspaces.helpers import _verify_workspace
from backend.config import settings
from backend.core.auth.base import AuthUser
from backend.models.documents.workspace_attachments import (
    DocumentWorkspaceAttachment,
    DocumentWorkspaceAttachmentRead,
)
from backend.modules.assets import AssetKind
from backend.modules.document_workspaces.export import (
    ExportError,
    content_type_for,
    export_filename,
    export_workspace,
)
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.object_storage import get_object_storage
from backend.modules.object_storage.base import ObjectNotFoundError, ObjectStorageError
from backend.modules.object_storage.quota import FreeStorageLimitReached
from backend.modules.permissions.data_access.export_admission import (
    attachment_headers,
    inline_headers,
    inline_viewable,
    require_export,
)

router = APIRouter(prefix="/document-workspaces", tags=["document-workspaces"])

_ALLOWED_ATTACHMENT_TYPES = frozenset(
    {
        "application/pdf",
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        "image/gif",
        "image/jpeg",
        "image/png",
        "image/webp",
        "text/csv",
        "text/markdown",
        "text/plain",
    }
)
_EXPORT_FORMATS = {"markdown", "html", "pdf", "docx", "odt"}


def _attachment_url(workspace_id: uuid.UUID, attachment_id: uuid.UUID) -> str:
    return f"/api/document-workspaces/{workspace_id}/attachments/{attachment_id}/content"


def _attachment_read(attachment: DocumentWorkspaceAttachment) -> DocumentWorkspaceAttachmentRead:
    return DocumentWorkspaceAttachmentRead.model_validate(
        attachment,
        update={"url": _attachment_url(attachment.workspace_id, attachment.id)},
    )


def _safe_filename(filename: str | None) -> str:
    basename = os.path.basename(filename or "").strip()
    return (basename or "attachment")[:512]


@router.post(
    "/{workspace_id}/attachments",
    response_model=DocumentWorkspaceAttachmentRead,
    status_code=status.HTTP_201_CREATED,
)
async def upload_document_workspace_attachment(
    workspace_id: uuid.UUID,
    file: UploadFile = File(...),
    user: AuthUser = Depends(get_current_user),
) -> DocumentWorkspaceAttachmentRead:
    with get_session() as session:
        workspace = _verify_workspace(
            session, workspace_id, user, required_capability="asset.write.content"
        )
        verify_project_irb_active(
            session,
            workspace.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )

        filename = _safe_filename(file.filename)
        content_type = file.content_type or "application/octet-stream"
        if content_type not in _ALLOWED_ATTACHMENT_TYPES:
            raise HTTPException(
                status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
                detail="File type not supported",
            )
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

        actor_id = parse_actor(user)
        attachment_id = uuid.uuid4()
        blob_key = f"document-workspace-attachments/{workspace.id}/{attachment_id}"
        try:
            get_object_storage().put(blob_key, data, content_type=content_type)
        except FreeStorageLimitReached:
            raise
        except ObjectStorageError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Attachment storage unavailable",
            ) from exc
        attachment = DocumentWorkspaceAttachment(
            id=attachment_id,
            workspace_id=workspace.id,
            project_id=workspace.project_id,
            tenant_id=workspace.tenant_id,
            blob_key=blob_key,
            filename=filename,
            content_type=content_type,
            size_bytes=len(data),
            uploaded_by=actor_id,
        )
        session.add(attachment)
        publish_and_persist(
            session,
            build_domain_event(
                verb="document_workspace.attachment.upload",
                asset_kind=AssetKind.DOCUMENT_WORKSPACE.value,
                asset_id=workspace.id,
                project_id=workspace.project_id,
                actor_id=actor_id,
                payload={
                    "attachment_id": str(attachment.id),
                    "filename": filename,
                    "content_type": content_type,
                    "size_bytes": len(data),
                },
            ),
        )
        session.commit()
        session.refresh(attachment)
        return _attachment_read(attachment)


@router.get("/{workspace_id}/attachments/{attachment_id}/content")
def download_document_workspace_attachment(
    workspace_id: uuid.UUID,
    attachment_id: uuid.UUID,
    download: bool = Query(
        default=False,
        description=(
            "Download the attachment instead of viewing it in the workspace. "
            "Viewing a safe media type needs read access; downloading, or any "
            "type that cannot be shown inline, needs export access."
        ),
    ),
    user: AuthUser = Depends(get_current_user),
) -> Response:
    with get_session() as session:
        workspace = _verify_workspace(session, workspace_id, user)
        verify_project_export_controls(
            session,
            workspace.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        attachment = session.get(DocumentWorkspaceAttachment, attachment_id)
        if attachment is None or attachment.workspace_id != workspace.id:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Attachment not found",
            )
        # Attachments are governed as part of their workspace: viewing one is
        # reading the workspace, downloading it is exporting the workspace.
        if not download and inline_viewable(attachment.content_type):
            headers = inline_headers(attachment.content_type, attachment.filename)
        else:
            receipt = require_export(
                session, workspace.project_id, AssetKind.DOCUMENT_WORKSPACE, workspace.id
            )
            headers = attachment_headers(receipt, attachment.filename)
        try:
            data = get_object_storage().get(attachment.blob_key)
        except ObjectNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Attachment not found",
            ) from exc
        except ObjectStorageError as exc:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Attachment storage unavailable",
            ) from exc
        return Response(
            content=data,
            media_type=attachment.content_type,
            headers={
                **headers,
                "Content-Length": str(len(data)),
                "Cache-Control": "private, max-age=300",
            },
        )


@router.get("/{workspace_id}/export")
def export_document_workspace(
    workspace_id: uuid.UUID,
    format: Literal["markdown", "html", "pdf", "docx", "odt"] = Query(default="markdown"),
    user: AuthUser = Depends(get_current_user),
) -> Response:
    if format not in _EXPORT_FORMATS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Unsupported export format",
        )
    with get_session() as session:
        workspace = _verify_workspace(session, workspace_id, user)
        verify_project_export_controls(
            session,
            workspace.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        # The rendered file carries the complete workspace and its attachments.
        receipt = require_export(
            session, workspace.project_id, AssetKind.DOCUMENT_WORKSPACE, workspace.id
        )
        try:
            content = export_workspace(workspace, format)
        except ValueError as exc:
            # Caller asked for a format the workspace can't produce
            # (e.g. odt on a legacy BlockNote workspace). 400 — the
            # client should request a different format or wait for
            # the workspace to be migrated.
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        except ExportError as exc:
            # UNO sidecar failure / blob read failure. Redacted
            # detail; the chained cause is in the server log.
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="export pipeline temporarily unavailable",
            ) from exc
        media_type = content_type_for(format)
        filename = export_filename(workspace.name, format)
        return Response(
            content=content,
            media_type=media_type,
            headers={**attachment_headers(receipt, filename), "Cache-Control": "no-store"},
        )
