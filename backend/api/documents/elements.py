"""Document element routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Request
from sqlmodel import col, select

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
from backend.models.documents.documents import Document, DocumentElement, DocumentElementRead

router = APIRouter()


@router.get("/{document_id}/elements", response_model=list[DocumentElementRead])
def list_elements(
    document_id: uuid.UUID,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> list[DocumentElementRead]:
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
        statement = (
            select(DocumentElement)
            .where(DocumentElement.document_id == document_id)
            .order_by(col(DocumentElement.element_index))
        )
        elements = session.exec(statement).all()
        if doc.project_id is not None:
            record_project_disclosure(
                session=session,
                project_id=doc.project_id,
                actor=user,
                asset_type="document_elements",
                asset_id=document_id,
                details={"element_count": len(elements)},
                ip_address=request.client.host if request.client else None,
                user_agent=request.headers.get("user-agent"),
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
        return [DocumentElementRead.model_validate(e) for e in elements]


__all__ = ["list_elements", "router"]
