"""Shared helpers for document API route groups."""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request, status
from sqlmodel import Session

from backend.api.deps import (
    ProjectPolicyOperation,
    record_project_disclosure,
    verify_project_capability,
)
from backend.core.auth.base import AuthUser
from backend.core.auth.viewer_principal import reads_through_app
from backend.models.documents.documents import Document, DocumentRead
from backend.modules.document_citations.access import CONTENT_CAPABILITY, released_to_app_viewer


def document_read(doc: Document) -> DocumentRead:
    read = DocumentRead.model_validate(doc)
    read.has_original_blob = bool(doc.original_blob_key)
    return read


def verify_document_access(
    doc: Document,
    user: AuthUser,
    session,
    *,
    required_capability: str = "asset.read.metadata",
) -> None:
    """Verify the caller holds ``required_capability`` on the document's project.

    A reader of a published app asking for content reads it only when the app
    releases the document as evidence: its built-in viewer capabilities include
    content read, so they never decide document content on their own.

    Raises HTTP 404 on denial (anti-enumeration, same shape as
    ``verify_project_access`` / ``verify_project_capability``).
    """
    if doc.project_id is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found",
        )
    if required_capability == CONTENT_CAPABILITY and reads_through_app(user):
        if doc.id not in released_to_app_viewer(session, user, [doc.id]):
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
        return
    verify_project_capability(
        session,
        doc.project_id,
        user,
        required_capability=required_capability,
        detail="Document not found",
    )


def record_document_read_disclosure(
    session: Session,
    doc: Document,
    user: AuthUser,
    request: Request,
    *,
    asset_type: str,
    details: dict[str, Any],
) -> None:
    """Record that ``user`` read text of ``doc`` (a page, a quote check)."""

    if doc.project_id is None:
        return
    record_project_disclosure(
        session=session,
        project_id=doc.project_id,
        actor=user,
        asset_type=asset_type,
        asset_id=doc.id,
        details=details,
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
    )
