"""Document CRUD and lifecycle routes."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    apply_patch,
    get_session,
    parse_actor,
    verify_document_consent_active,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
    visible_project_ids,
)
from backend.api.documents.common import document_read as _document_read
from backend.api.documents.common import verify_document_access
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_asset_reads import resolve_asset_metadata
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    visible_scoped_row_or_none,
)
from backend.core.ops.audit_log import record_event
from backend.models.documents.documents import Document, DocumentCreate, DocumentRead
from backend.models.projects.projects import get_project_tenant_id
from backend.modules.assets import AssetKind
from backend.modules.assets.lifecycle import AssetLifecycleAction, apply_asset_lifecycle
from backend.modules.project_branches.copy_on_write import ensure_working_copy

router = APIRouter()

_DOCUMENT_ALLOWED_FIELDS = {"title", "mime_type", "project_id", "extra_metadata"}


def _visible_document_or_404(session: Session, document_id: uuid.UUID) -> Document:
    """Resolve a document id through the checked-out branch's overlay.

    A branch working copy carries a new id, so the logical id the operator
    holds only resolves through the branch-change link.
    """

    doc = visible_scoped_row_or_none(session, Document, document_id)
    if doc is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document not found",
        )
    return doc


def _branch_document_lifecycle(
    session: Session,
    doc: Document,
    *,
    action: AssetLifecycleAction,
    user: AuthUser,
) -> Document:
    """Apply a delete/restore inside the checked-out branch, on a copy."""

    if doc.project_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "This document belongs to no project, so a project branch "
                "cannot hold a copy of it. Switch to Main to change it."
            ),
        )
    result = apply_asset_lifecycle(
        session,
        kind=AssetKind.DOCUMENT,
        asset_id=doc.id,
        project_id=doc.project_id,
        action=action,
        actor_id=parse_actor(user),
    )
    asset = result.asset
    assert isinstance(asset, Document)
    return asset


@router.post("", response_model=DocumentRead, status_code=status.HTTP_201_CREATED)
def create_document(
    body: DocumentCreate,
    user: AuthUser = Depends(get_current_user),
) -> DocumentRead:
    if body.project_id is None:
        # Orphan documents would dodge every authorization gate -
        # ``visible_project_ids`` would never surface them in lists,
        # but the row would exist and the creator would still hold
        # its UUID. Require an explicit project so every document is
        # bound to a verifiable membership scope.
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="project_id is required",
        )
    with get_session() as session:
        # The content-write capability is required to create. Replaces the
        # prior owner-only check that locked legitimate project members out
        # of the create path.
        verify_project_capability(
            session,
            body.project_id,
            user,
            required_capability="asset.write.content",
            detail="Project not found",
        )
        # IRB gate on direct-create path too. The pipeline
        # upload endpoint is the primary data-addition entry point
        # but this endpoint also lands a Document row in the
        # project - a lapsed protocol must block it with the
        # same 403 shape.
        verify_project_irb_active(
            session,
            body.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        # Documents carry their project's tenant from birth; DocumentCreate
        # has no tenant field, so derive it here like every other creation path.
        doc = Document(
            **body.model_dump(),
            tenant_id=get_project_tenant_id(session, body.project_id),
        )
        session.add(doc)
        session.commit()
        session.refresh(doc)
        return _document_read(doc)


@router.get("", response_model=list[DocumentRead])
def list_documents(
    project_id: Optional[uuid.UUID] = Query(default=None),
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    include_deleted: bool = Query(default=False),
    deleted_only: bool = Query(default=False),
    include_archived: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> list[DocumentRead]:
    """List documents for the current user.

    By default excludes soft-deleted and archived documents. Pass
    `include_deleted=true` to include soft-deleted rows alongside active ones,
    `deleted_only=true` to see only the trash, and `include_archived=true` to
    include archived rows in either listing.
    """
    with get_session() as session:
        # Show every project the caller can reach - owned, direct
        # member, or group member - not just owner_id matches.
        # Empty set short-circuits to an empty list before hitting the
        # DB so an outsider's request doesn't even run the document query.
        project_ids = visible_project_ids(session, user)
        if not project_ids:
            return []
        statement = (
            select(Document)
            .where(col(Document.project_id).in_(project_ids))
            .offset(offset)
            .limit(limit)
        )
        if project_id is not None:
            statement = statement.where(Document.project_id == project_id)
        if deleted_only:
            statement = statement.where(col(Document.deleted_at).is_not(None))
        elif not include_deleted:
            statement = statement.where(col(Document.deleted_at).is_(None))
        if not include_archived:
            statement = statement.where(col(Document.archived_at).is_(None))
        statement = statement.order_by(col(Document.created_at).desc())
        docs = session.exec(statement).all()
        return [_document_read(d) for d in docs]


@router.get("/{document_id}", response_model=DocumentRead)
def get_document(
    document_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> DocumentRead:
    with get_session() as session:
        resolved = resolve_asset_metadata(session, Document, "document", document_id)
        if resolved is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Document not found")
        doc, logical_id = resolved
        verify_document_access(doc, user, session)
        # Consent gate. Revoked consent on any subject
        # withdraws the document - researchers keep seeing the
        # row in the list (so they know it existed) but can't
        # fetch content until the revocation is cleared.
        for consent_id in {document_id, logical_id, doc.id}:
            verify_document_consent_active(session, consent_id)
        # Export-controls gate. ITAR/EAR-classified
        # projects require the caller to be admin, owner, or
        # us_person_certified. Unclassified projects pass.
        if doc.project_id is not None:
            verify_project_export_controls(
                session,
                doc.project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_READ_METADATA,
            )
        return _document_read(doc)


@router.delete("/{document_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_document(
    document_id: uuid.UUID,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Soft-delete a document.

    The row is not immediately removed - it is marked with `deleted_at`
    and stays queryable via `list_documents?include_deleted=true` for the
    retention window configured by `LODGE_RETENTION_DAYS`. After the
    window expires, the retention purge job hard-deletes the row and its
    chunks.
    """
    with get_session() as session:
        # A branch that already forked this document holds it under a new id,
        # so a raw get would report the operator's own working copy missing.
        doc = _visible_document_or_404(session, document_id)
        verify_document_access(doc, user, session, required_capability="asset.write.content")
        if doc.deleted_at is not None:
            # Already soft-deleted: idempotent success.
            return
        if current_project_branch_id() is not None:
            # Deleting a Main-owned document from inside a branch reached the
            # flush guard. The delete has to be a branch-local fact on a
            # branch-owned copy that merge can promote or discard.
            doc = _branch_document_lifecycle(session, doc, action="delete", user=user)
        else:
            doc.deleted_at = datetime.now(timezone.utc)
            session.add(doc)
        session.commit()
        record_event(
            session=session,
            event_type="document.delete",
            actor=user,
            target_type="document",
            target_id=str(document_id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"title": doc.title, "project_id": str(doc.project_id)},
        )


@router.post("/{document_id}/restore", response_model=DocumentRead)
def restore_document(
    document_id: uuid.UUID,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> DocumentRead:
    """Restore a soft-deleted document within the retention window.

    After the retention purge has run, the row is gone and restoration
    is no longer possible.
    """
    with get_session() as session:
        doc = _visible_document_or_404(session, document_id)
        verify_document_access(doc, user, session, required_capability="asset.write.content")
        if doc.deleted_at is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Document is not deleted",
            )
        if current_project_branch_id() is not None:
            doc = _branch_document_lifecycle(session, doc, action="restore_deleted", user=user)
        else:
            doc.deleted_at = None
            session.add(doc)
        session.commit()
        session.refresh(doc)
        record_event(
            session=session,
            event_type="document.restore",
            actor=user,
            target_type="document",
            target_id=str(document_id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"title": doc.title},
        )
        return _document_read(doc)


@router.put("/{document_id}", response_model=DocumentRead)
def update_document(
    document_id: uuid.UUID,
    body: DocumentCreate,
    user: AuthUser = Depends(get_current_user),
) -> DocumentRead:
    with get_session() as session:
        doc = _visible_document_or_404(session, document_id)
        verify_document_access(doc, user, session, required_capability="asset.write.content")
        patch_data = body.model_dump(exclude_unset=True)
        next_project_id = patch_data.get("project_id")
        if next_project_id is not None and next_project_id != doc.project_id:
            verify_project_capability(
                session,
                next_project_id,
                user,
                required_capability="asset.write.content",
                detail="Target project not found",
            )
            verify_project_irb_active(
                session,
                next_project_id,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
            verify_project_export_controls(
                session,
                next_project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
        # Retitling or re-filing a Main-owned document while a branch is
        # checked out reached the flush guard; the edit belongs on a
        # branch-owned copy.
        doc = ensure_working_copy(
            session,
            doc,
            resource_kind=AssetKind.DOCUMENT.value,
            display_name=doc.title,
            actor_id=parse_actor(user),
        )
        apply_patch(doc, patch_data, allowed_fields=_DOCUMENT_ALLOWED_FIELDS)
        session.add(doc)
        session.commit()
        session.refresh(doc)
        return _document_read(doc)


__all__ = [
    "create_document",
    "delete_document",
    "get_document",
    "list_documents",
    "restore_document",
    "router",
    "update_document",
]
