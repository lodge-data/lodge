"""Document page text and quote verification routes.

Both read document content: they require ``asset.read.content`` on the
document's project (404 on denial, as for a missing or deleted document),
active consent, export controls, and record disclosure on protected projects.
A viewer of a published app reads only documents the app releases as evidence
(``verify_document_access`` decides it in place of that capability).
Handlers are plain ``def`` so FastAPI runs their database and text work in its
threadpool instead of on the event loop.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from fastapi import APIRouter, Depends, HTTPException, Path, Query, Request, status
from pydantic import BaseModel, Field, model_validator
from sqlmodel import Session

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_or_404,
    get_session,
    verify_document_consent_active,
    verify_project_export_controls,
)
from backend.api.documents.common import record_document_read_disclosure, verify_document_access
from backend.core.auth.base import AuthUser
from backend.models.documents.documents import Document
from backend.modules.document_citations.access import CONTENT_CAPABILITY
from backend.modules.document_citations.page_text import MAX_PAGE_TEXT_CHARS, load_page_text
from backend.modules.document_citations.verification import (
    MAX_QUOTE_CHARS,
    CitationInputError,
    verify_document_quote,
)

router = APIRouter()


class PageElementRead(BaseModel):
    element_id: str
    element_index: int
    element_type: str
    start_offset: int
    end_offset: int


class DocumentPageRead(BaseModel):
    document_id: uuid.UUID
    page_number: int
    text: str
    char_count: int
    elements: list[PageElementRead]


class VerifyQuoteRequest(BaseModel):
    quote: str = Field(min_length=1, max_length=MAX_QUOTE_CHARS)
    page_number: Optional[int] = Field(default=None, ge=1)
    chunk_id: Optional[uuid.UUID] = None
    chunk_index: Optional[int] = Field(default=None, ge=0)

    @model_validator(mode="after")
    def _one_location(self) -> "VerifyQuoteRequest":
        given = [
            name
            for name in ("page_number", "chunk_id", "chunk_index")
            if getattr(self, name) is not None
        ]
        if len(given) != 1:
            raise ValueError("cite exactly one of page_number, chunk_id or chunk_index")
        return self


class QuoteVerificationRead(BaseModel):
    status: str
    verified: bool
    document_id: uuid.UUID
    page_number: Optional[int]
    chunk_id: Optional[uuid.UUID]
    chunk_index: Optional[int]
    match: Optional[dict[str, Any]]
    found_on_pages: list[int]
    search_truncated: bool
    detail: Optional[str]


def _scoped_document(
    session: Session, document_id: uuid.UUID, project_id: Optional[uuid.UUID]
) -> Document:
    """The document, or 404 when it is missing, soft-deleted, or outside the
    project a scoped caller (an App Workspace app, an SDK client) names."""

    doc = get_or_404(session, Document, document_id, detail="Document not found")
    if doc.deleted_at is not None or (project_id is not None and doc.project_id != project_id):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
    return doc


@router.get("/{document_id}/pages/{page_number}", response_model=DocumentPageRead)
def get_document_page(
    document_id: uuid.UUID,
    request: Request,
    page_number: int = Path(ge=1),
    project_id: Optional[uuid.UUID] = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> DocumentPageRead:
    """One page's text, assembled from its parsed elements in order and joined
    by a blank line, with each element's offsets in that text. ``project_id``,
    when given, must be the document's project."""

    with get_session() as session:
        doc = _scoped_document(session, document_id, project_id)
        verify_document_access(doc, user, session, required_capability=CONTENT_CAPABILITY)
        verify_document_consent_active(session, document_id)
        if doc.project_id is not None:
            verify_project_export_controls(
                session,
                doc.project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
        page = load_page_text(session, document_id=document_id, page_number=page_number)
        if page is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Page not found")
        if len(page.text) > MAX_PAGE_TEXT_CHARS:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=(
                    f"Page {page_number} has {len(page.text)} characters, more than the "
                    f"{MAX_PAGE_TEXT_CHARS} this route returns; read it from "
                    f"/api/documents/{document_id}/elements"
                ),
            )
        record_document_read_disclosure(
            session,
            doc,
            user,
            request,
            asset_type="document_page",
            details={"page_number": page_number, "element_count": len(page.elements)},
        )
        return DocumentPageRead(
            document_id=document_id,
            page_number=page_number,
            text=page.text,
            char_count=len(page.text),
            elements=[
                PageElementRead(
                    element_id=span.element_id,
                    element_index=span.element_index,
                    element_type=span.element_type,
                    start_offset=span.start,
                    end_offset=span.end,
                )
                for span in page.elements
            ],
        )


@router.post("/{document_id}/verify-quote", response_model=QuoteVerificationRead)
def verify_quote(
    document_id: uuid.UUID,
    body: VerifyQuoteRequest,
    request: Request,
    project_id: Optional[uuid.UUID] = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> QuoteVerificationRead:
    """Check that ``quote`` appears verbatim (normalised) on the cited page or
    chunk. A mismatch is a 200 with ``status`` set, not an error."""

    with get_session() as session:
        doc = _scoped_document(session, document_id, project_id)
        verify_document_access(doc, user, session, required_capability=CONTENT_CAPABILITY)
        verify_document_consent_active(session, document_id)
        if doc.project_id is not None:
            verify_project_export_controls(
                session,
                doc.project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
        try:
            verification = verify_document_quote(
                session,
                document=doc,
                quote=body.quote,
                page_number=body.page_number,
                chunk_id=body.chunk_id,
                chunk_index=body.chunk_index,
            )
        except CitationInputError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)
            ) from exc
        record_document_read_disclosure(
            session,
            doc,
            user,
            request,
            asset_type="document_quote_verification",
            details={
                "page_number": verification.page_number,
                "chunk_index": verification.chunk_index,
                "status": verification.status,
            },
        )
        return QuoteVerificationRead.model_validate(verification.as_dict())


__all__ = ["get_document_page", "router", "verify_quote"]
