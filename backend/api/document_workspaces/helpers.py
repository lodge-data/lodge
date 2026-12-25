"""Shared helpers for document workspace routes."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException, Request, status
from sqlmodel import col, select

from backend.api.deps import (
    ProjectPolicyOperation,
    get_or_404,
    verify_asset_capability,
    verify_document_consent_active,
    verify_project_export_controls,
)
from backend.api.documents import verify_document_access
from backend.core.auth.base import AuthUser
from backend.core.authz.capabilities import capability_mutates
from backend.core.ops.audit_log import record_event
from backend.core.wopi.seed import seed_initial_docx
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import get_project_tenant_id
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge


def _document_text(session, document_id: uuid.UUID) -> str:
    """Return the materializable text for a source document.

    Joins all the document's chunks. When a document has no chunks
    (PDF extraction failed, OpenAlex / metadata-only connector, or
    a doc that hasn't finished ingestion), fall back to a minimal
    seed of ``# {title}`` + a one-line placeholder so the resulting
    workspace at least carries the source's identity instead of
    rendering empty in the editor. Without this fallback, forking
    a 0-chunk document would silently produce an empty workspace
    that looks broken to the user.
    """
    chunks = session.scalars(
        select(DocumentChunk)
        .where(DocumentChunk.document_id == document_id)
        .order_by(col(DocumentChunk.chunk_index).asc())
    ).all()
    text = "\n\n".join(chunk.content for chunk in chunks)
    if text.strip():
        return text
    document = session.get(Document, document_id)
    title = (document.title if document is not None else None) or "Untitled source"
    return f"# {title}\n\n_The source document has no extracted text yet — start drafting here._"


def _verify_workspace(
    session,
    workspace_id: uuid.UUID,
    user: AuthUser,
    *,
    required_capability: str = "asset.read.metadata",
) -> DocumentWorkspace:
    workspace = get_or_404(
        session,
        DocumentWorkspace,
        workspace_id,
        detail="Document workspace not found",
    )
    if workspace.archived_at is not None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Document workspace not found",
        )
    verify_asset_capability(
        session,
        project_id=workspace.project_id,
        asset_kind=AssetKind.DOCUMENT_WORKSPACE,
        asset_id=workspace.id,
        user=user,
        required_capability=required_capability,
        detail="Document workspace not found",
    )
    if workspace.source_document_id is not None:
        verify_document_consent_active(session, workspace.source_document_id)
    verify_project_export_controls(
        session,
        workspace.project_id,
        user,
        # Follows what the caller is here to DO, which the capability now names
        # directly. Read off the catalog GRADE rather than compared against a
        # literal, so a second write-grade capability arriving here cannot
        # silently fall through to the read operation.
        operation=(
            ProjectPolicyOperation.ASSET_WRITE_CONTENT
            if capability_mutates(required_capability)
            else ProjectPolicyOperation.ASSET_READ_METADATA
        ),
    )
    return workspace


def _source_document_for_workspace(
    session,
    project_id: uuid.UUID,
    source_document_id: uuid.UUID,
    user: AuthUser,
    *,
    project_mismatch_status: int = status.HTTP_404_NOT_FOUND,
    project_mismatch_detail: str = "Source document not found",
) -> Document:
    source_doc = get_or_404(
        session,
        Document,
        source_document_id,
        detail="Source document not found",
    )
    verify_document_access(source_doc, user, session)
    verify_document_consent_active(session, source_doc.id)
    if source_doc.project_id != project_id:
        raise HTTPException(
            status_code=project_mismatch_status,
            detail=project_mismatch_detail,
        )
    return source_doc


def _audit_source_open(
    session,
    request: Request,
    user: AuthUser,
    *,
    decision: str,
    workspace_id: uuid.UUID,
    project_id: uuid.UUID,
    source_document_id: uuid.UUID,
) -> None:
    record_event(
        session=session,
        event_type="document_workspace.source_open",
        actor=user,
        target_type=AssetKind.DOCUMENT_WORKSPACE.value,
        target_id=str(workspace_id),
        ip_address=request.client.host if request.client else None,
        user_agent=request.headers.get("user-agent"),
        details={
            "decision": decision,
            "project_id": str(project_id),
            "source_document_id": str(source_document_id),
        },
    )


def _add_source_workspace(
    session,
    *,
    project_id: uuid.UUID,
    source_doc: Document,
    actor_id: uuid.UUID,
    name: str | None,
    description: str | None = None,
    content_format: str = "docx",
    materialized_text: str | None = None,
    legacy_blocknote_json: dict[str, Any] | None = None,
    settings_json: dict[str, Any] | None = None,
) -> DocumentWorkspace:
    seed_text = (
        materialized_text
        if materialized_text is not None
        else _document_text(session, source_doc.id)
    )
    workspace = DocumentWorkspace(
        project_id=project_id,
        tenant_id=get_project_tenant_id(session, project_id),
        name=name or source_doc.title,
        description=description,
        source_document_id=source_doc.id,
        content_format=content_format,
        # ``materialized_text`` is the indexer cache after the cutover.
        # Pre-populate with the seed corpus text so search hits the
        # workspace until the reextract worker (post-WOPI-save) refreshes
        # the cache from the actual docx bytes.
        materialized_text=seed_text,
        legacy_blocknote_json=legacy_blocknote_json or {},
        settings_json=settings_json or {},
        created_by=actor_id,
    )
    session.add(workspace)
    session.flush()
    # Seed the v1 docx blob — high-fidelity source bytes when the
    # corpus row is already docx, otherwise pandoc-convert the seed
    # text. ``seed_initial_docx`` writes the asset_versions row labeled
    # "original source" so the user can always restore the upstream
    # content even after heavy editing.
    seed_initial_docx(
        session,
        workspace,
        source_doc=source_doc,
        seed_markdown=seed_text,
        actor_id=actor_id,
        label="original source",
    )
    record_edge(
        session,
        upstream_kind=AssetKind.DOCUMENT,
        upstream_id=source_doc.id,
        downstream_kind=AssetKind.DOCUMENT_WORKSPACE,
        downstream_id=workspace.id,
        edge_type="edited_from",
        edge_metadata={"phase": "16", "mode": "derivative_workspace"},
        created_by=actor_id,
        tenant_id=workspace.tenant_id,
    )
    return workspace
