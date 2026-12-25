"""Original document file route."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import Response

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_or_404,
    get_session,
    record_project_disclosure,
    verify_document_consent_active,
    verify_project_export_controls,
)
from backend.api.documents.common import verify_document_access
from backend.core.auth.base import AuthUser
from backend.models.documents.documents import Document, document_parent_tenant_id
from backend.modules.object_storage import (
    ObjectNotFoundError,
    ObjectStorageBackend,
    ObjectStorageError,
    project_storage_scope,
)
from backend.modules.permissions.data_access.export_admission import (
    attachment_headers,
    inline_headers,
    inline_viewable,
    personal_document_receipt,
    require_document_export,
    require_document_read,
)

router = APIRouter()


def _read_original(
    doc: Document, storage: ObjectStorageBackend, tenant_id: uuid.UUID | None
) -> bytes:
    """Read under the document's own project scope, like file downloads.

    The request's tenant context is empty for a system administrator, so
    relying on it made every original unreadable to them.
    """
    blob_key = doc.original_blob_key
    if blob_key is None:
        raise ObjectNotFoundError("Original document file not found")
    if doc.project_id is None:
        return storage.get(blob_key)
    with project_storage_scope(tenant_id, doc.project_id):
        return storage.get(blob_key)


@router.get(
    "/{document_id}/original",
    response_class=Response,
    responses={
        200: {
            "content": {
                "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
            },
            "description": "Original uploaded or connector-ingested file bytes.",
        }
    },
)
def get_document_original(
    document_id: uuid.UUID,
    request: Request,
    download: bool = Query(
        default=False,
        description=(
            "Download the original instead of viewing it. Viewing a safe media "
            "type needs read access to the document and every chunk and element; "
            "downloading, or any type that cannot be shown inline, needs export."
        ),
    ),
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Return the original uploaded/connector file bytes.

    The storage key is read from the authorized Document row only. This keeps
    the original-file path under the same project, consent, export-control, and
    disclosure gates as extracted chunks/elements. The original carries every
    chunk and element, so viewing it requires reading all of them and
    downloading it requires exporting all of them.
    """
    with get_session() as session:
        doc = get_or_404(session, Document, document_id, detail="Document not found")
        verify_document_access(doc, user, session)
        verify_document_consent_active(session, document_id)
        if doc.project_id is not None:
            verify_project_export_controls(
                session,
                doc.project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
        media_type = doc.mime_type or "application/octet-stream"
        filename = doc.title or doc.source_path or str(document_id)
        if not download and inline_viewable(media_type):
            if doc.project_id is not None:
                require_document_read(session, doc.project_id, doc.id)
            headers = inline_headers(media_type, filename)
        else:
            receipt = (
                require_document_export(session, doc.project_id, doc.id)
                if doc.project_id is not None
                else personal_document_receipt(doc.project_id)
            )
            headers = attachment_headers(receipt, filename)
        blob_key = doc.original_blob_key
        if not blob_key:
            raise HTTPException(
                status_code=404,
                detail="Original document file not found",
            )

        import backend.api.documents as documents_api

        try:
            data = _read_original(
                doc,
                documents_api.get_object_storage(),
                document_parent_tenant_id(session, doc),
            )
        except ObjectNotFoundError as exc:
            raise HTTPException(
                status_code=404,
                detail="Original document file not found",
            ) from exc
        except ObjectStorageError as exc:
            raise HTTPException(
                status_code=503,
                detail="Original document storage is unavailable",
            ) from exc

        if doc.project_id is not None:
            record_project_disclosure(
                session=session,
                project_id=doc.project_id,
                actor=user,
                asset_type="document_original",
                asset_id=document_id,
                details={"byte_count": len(data), "mime_type": doc.mime_type},
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )

        return Response(content=data, media_type=media_type, headers=headers)


__all__ = ["get_document_original", "router"]
