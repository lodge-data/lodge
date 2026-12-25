"""Document version snapshot routes."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import (
    ProjectPolicyOperation,
    get_or_404,
    get_session,
    parse_actor,
    verify_document_consent_active,
    verify_project_export_controls,
)
from backend.api.documents.common import document_read, verify_document_access
from backend.core.auth.base import AuthUser
from backend.models.assets.versions import AssetVersionRead, AssetVersionSummary
from backend.models.documents.documents import Document, DocumentRead
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.versions import (
    AssetVersionNotFoundError,
    DocumentSnapshotError,
    RestoreError,
    build_version_diff_response,
    count_versions,
    get_version,
    list_versions,
    restore_document_metadata,
    snapshot_document,
)

router = APIRouter(prefix="/documents", tags=["documents"])


class DocumentSnapshotRequest(BaseModel):
    """Optional body for manual snapshot."""

    label: Optional[str] = Field(default=None, max_length=256)


@router.post(
    "/{document_id}/versions",
    response_model=AssetVersionSummary,
    status_code=status.HTTP_201_CREATED,
)
def create_document_version(
    document_id: uuid.UUID,
    body: DocumentSnapshotRequest | None = None,
    user: AuthUser = Depends(get_current_user),
) -> AssetVersionSummary:
    """Pin a manual snapshot of the document."""
    with get_session() as session:
        doc = get_or_404(session, Document, document_id, detail="Document not found")
        verify_document_access(doc, user, session, required_capability="asset.write.content")
        verify_document_consent_active(session, document_id)
        if doc.project_id is not None:
            verify_project_export_controls(
                session,
                doc.project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
            )
        label = body.label if body is not None else None
        try:
            version = snapshot_document(
                session, document_id, label=label, actor_id=parse_actor(user)
            )
        except DocumentSnapshotError as e:
            raise HTTPException(status_code=500, detail=str(e)) from e
        session.commit()
        session.refresh(version)
        return AssetVersionSummary.model_validate(version)


@router.get("/{document_id}/versions", response_model=list[AssetVersionSummary])
def list_document_versions(
    document_id: uuid.UUID,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> list[AssetVersionSummary]:
    """Newest-first page of snapshot summaries."""
    with get_session() as session:
        doc = get_or_404(session, Document, document_id, detail="Document not found")
        verify_document_access(doc, user, session)
        rows = list_versions(session, AssetKind.DOCUMENT, document_id, limit=limit, offset=offset)
        return [AssetVersionSummary.model_validate(r) for r in rows]


@router.get("/{document_id}/versions/count")
def count_document_versions(
    document_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Exact version count for pagination."""
    with get_session() as session:
        doc = get_or_404(session, Document, document_id, detail="Document not found")
        verify_document_access(doc, user, session)
        return {"count": count_versions(session, AssetKind.DOCUMENT, document_id)}


@router.get(
    "/{document_id}/versions/{version_id}",
    response_model=AssetVersionRead,
)
def read_document_version(
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> AssetVersionRead:
    """Fetch the full snapshot payload."""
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
        try:
            version = get_version(session, version_id)
        except AssetVersionNotFoundError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e
        if version.asset_id != document_id or version.asset_kind != AssetKind.DOCUMENT.value:
            raise HTTPException(status_code=404, detail="Version not found")
        return AssetVersionRead.model_validate(version)


@router.post(
    "/{document_id}/versions/{version_id}/restore",
    response_model=DocumentRead,
)
def restore_document_version(
    document_id: uuid.UUID,
    version_id: uuid.UUID,
    user: AuthUser = Depends(require_tenant_capability("tenant.asset.manage")),
) -> DocumentRead:
    """Admin-only: restore the document's metadata from a past snapshot."""
    with get_session() as session:
        doc = get_or_404(session, Document, document_id, detail="Document not found")
        verify_document_access(doc, user, session, required_capability="asset.write.content")
        if doc.project_id is not None:
            verify_project_export_controls(
                session,
                doc.project_id,
                user,
                operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
            )
        try:
            version = get_version(session, version_id)
        except AssetVersionNotFoundError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e
        if version.asset_id != document_id or version.asset_kind != AssetKind.DOCUMENT.value:
            raise HTTPException(status_code=404, detail="Version not found")
        try:
            restored = restore_document_metadata(session, version_id, actor_id=parse_actor(user))
        except RestoreError as e:
            raise HTTPException(status_code=400, detail=str(e)) from e
        publish_and_persist(
            session,
            build_domain_event(
                verb="asset.restored",
                asset_kind=AssetKind.DOCUMENT.value,
                asset_id=restored.id,
                project_id=restored.project_id,
                actor_id=parse_actor(user),
                payload={
                    "version_id": str(version_id),
                    "version_number": int(version.version_number),
                },
            ),
        )
        session.commit()
        session.refresh(restored)
        return document_read(restored)


@router.get(
    "/{document_id}/versions/{before_id}/diff/{after_id}",
)
def diff_document_versions(
    document_id: uuid.UUID,
    before_id: uuid.UUID,
    after_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Diff two snapshots of the same document."""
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
        return build_version_diff_response(
            session,
            asset_id=document_id,
            kind=AssetKind.DOCUMENT,
            before_id=before_id,
            after_id=after_id,
        )
