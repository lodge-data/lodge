"""Document chunk routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_or_404,
    get_session,
    record_project_disclosure,
    verify_document_consent_active,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.documents.common import verify_document_access
from backend.core.auth.base import AuthUser
from backend.models.documents.documents import (
    Document,
    DocumentChunk,
    DocumentChunkCreate,
    DocumentChunkRead,
    document_parent_tenant_id,
)

router = APIRouter()


@router.post(
    "/{document_id}/chunks",
    response_model=DocumentChunkRead,
    status_code=status.HTTP_201_CREATED,
)
def create_chunk(
    document_id: uuid.UUID,
    body: DocumentChunkCreate,
    user: AuthUser = Depends(get_current_user),
) -> DocumentChunkRead:
    if body.document_id != document_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="document_id in body must match URL",
        )
    with get_session() as session:
        doc = get_or_404(session, Document, document_id, detail="Document not found")
        verify_document_access(doc, user, session, required_capability="asset.write.content")
        # Chunks are the actual text content that gets
        # embedded + indexed + searched. Adding them is data
        # collection, not metadata editing - same IRB gate.
        if doc.project_id is not None:
            verify_project_irb_active(
                session,
                doc.project_id,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
        # Revoked consent also blocks adding new derived
        # content from the withdrawn document.
        verify_document_consent_active(session, document_id)
        chunk = DocumentChunk(
            **body.model_dump(),
            tenant_id=document_parent_tenant_id(session, doc),
        )
        session.add(chunk)
        doc.chunk_count += 1
        session.add(doc)
        session.commit()
        session.refresh(chunk)
        return DocumentChunkRead.model_validate(chunk)


@router.get("/{document_id}/chunks", response_model=list[DocumentChunkRead])
def list_chunks(
    document_id: uuid.UUID,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> list[DocumentChunkRead]:
    with get_session() as session:
        doc = get_or_404(session, Document, document_id, detail="Document not found")
        verify_document_access(doc, user, session)
        # Consent gate on the content path too - otherwise researchers
        # could read the raw text via chunks even after revocation.
        verify_document_consent_active(session, document_id)
        # Export-controls gate on the content path. Chunks
        # carry the actual research text; gating only the metadata
        # endpoint would leave a trivial bypass.
        if doc.project_id is not None:
            verify_project_export_controls(
                session,
                doc.project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
        statement = (
            select(DocumentChunk)
            .where(DocumentChunk.document_id == document_id)
            .order_by(col(DocumentChunk.chunk_index))
        )
        chunks = session.exec(statement).all()
        # FERPA disclosure log. No-op on non-protected
        # projects. Emits AFTER the gates pass so unauthorized /
        # blocked-by-consent / blocked-by-export-controls reads
        # aren't recorded as disclosures (they weren't
        # disclosures - the access was denied). ``record_event``
        # commits internally on successful emission, so no outer
        # commit is issued here - that would double-commit on
        # protected projects and burn an empty commit on the
        # 99% common unprotected path.
        if doc.project_id is not None:
            record_project_disclosure(
                session=session,
                project_id=doc.project_id,
                actor=user,
                asset_type="document_chunks",
                asset_id=document_id,
                details={"chunk_count": len(chunks)},
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
        return [DocumentChunkRead.model_validate(c) for c in chunks]


__all__ = ["create_chunk", "list_chunks", "router"]
