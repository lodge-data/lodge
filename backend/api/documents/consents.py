"""Document consent tracking routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status

from backend.api.auth import get_current_user
from backend.api.deps import get_or_404, get_session, parse_actor
from backend.api.documents.common import verify_document_access
from backend.core.auth.base import AuthUser
from backend.models.documents.consents import (
    DocumentConsentCreate,
    DocumentConsentRead,
    DocumentConsentRevoke,
)
from backend.models.documents.documents import Document
from backend.modules.compliance.consent import (
    ConsentRecordError,
    list_consents,
    record_consent,
    revoke_consent,
)

router = APIRouter(prefix="/documents", tags=["documents"])


@router.get(
    "/{document_id}/consents",
    response_model=list[DocumentConsentRead],
)
def list_document_consents(
    document_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> list[DocumentConsentRead]:
    """Return every consent row for a document, newest-granted first.

    Unlike the content paths, this endpoint intentionally does not run the
    consent gate because researchers and admins need to see withdrawal state.
    """
    with get_session() as session:
        doc = get_or_404(session, Document, document_id, detail="Document not found")
        verify_document_access(doc, user, session)
        rows = list_consents(session, document_id)
        return [DocumentConsentRead.model_validate(r) for r in rows]


@router.post(
    "/{document_id}/consents",
    response_model=DocumentConsentRead,
    status_code=status.HTTP_201_CREATED,
)
def create_document_consent(
    document_id: uuid.UUID,
    body: DocumentConsentCreate,
    user: AuthUser = Depends(get_current_user),
) -> DocumentConsentRead:
    """Record consent from a subject for a document."""
    with get_session() as session:
        doc = get_or_404(session, Document, document_id, detail="Document not found")
        verify_document_access(doc, user, session, required_capability="asset.write.content")
        try:
            row = record_consent(
                session,
                document_id,
                basis=body.basis,
                subject_identifier=body.subject_identifier,
                granted_at=body.granted_at,
                notes=body.notes,
                created_by=parse_actor(user),
            )
        except ConsentRecordError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc
        session.commit()
        session.refresh(row)
        return DocumentConsentRead.model_validate(row)


@router.post(
    "/{document_id}/consents/{consent_id}/revoke",
    response_model=DocumentConsentRead,
)
def revoke_document_consent(
    document_id: uuid.UUID,
    consent_id: uuid.UUID,
    body: DocumentConsentRevoke,
    user: AuthUser = Depends(get_current_user),
) -> DocumentConsentRead:
    """Revoke a consent row."""
    with get_session() as session:
        doc = get_or_404(session, Document, document_id, detail="Document not found")
        verify_document_access(doc, user, session, required_capability="asset.write.content")
        try:
            row = revoke_consent(
                session,
                document_id,
                consent_id,
                reason=body.reason,
            )
        except ConsentRecordError as exc:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=str(exc)) from exc
        session.commit()
        session.refresh(row)
        return DocumentConsentRead.model_validate(row)
