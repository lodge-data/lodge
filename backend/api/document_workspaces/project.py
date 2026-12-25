"""Project-scoped document workspace routes."""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, Request, status
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_or_404,
    get_session,
    parse_actor,
    verify_document_consent_active,
    verify_project_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.document_workspaces.helpers import (
    _add_source_workspace,
    _audit_source_open,
    _document_text,
    _source_document_for_workspace,
)
from backend.api.documents import verify_document_access
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.core.wopi.seed import WorkspaceSeedError, seed_initial_docx
from backend.models.documents.documents import Document
from backend.models.documents.workspaces import (
    DocumentWorkspace,
    DocumentWorkspaceCreate,
    DocumentWorkspaceRead,
)
from backend.models.projects.projects import Project, get_project_tenant_id
from backend.modules.assets import AssetKind
from backend.modules.assets.lifecycle import apply_asset_lifecycle
from backend.modules.assets.lifecycle_events import publish_asset_created
from backend.modules.events.bus import build_domain_event, publish_and_persist

project_router = APIRouter()


@project_router.post(
    "",
    response_model=DocumentWorkspaceRead,
    status_code=status.HTTP_201_CREATED,
)
def create_document_workspace(
    project_id: uuid.UUID,
    body: DocumentWorkspaceCreate,
    user: AuthUser = Depends(get_current_user),
) -> DocumentWorkspaceRead:
    with get_session() as session:
        verify_project_capability(
            session,
            project_id,
            user,
            "asset.write.content",
            detail="Project not found",
        )
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )

        source_doc: Document | None = None
        seeded_text = body.materialized_text or ""
        if body.source_document_id is not None:
            source_doc = _source_document_for_workspace(
                session,
                project_id,
                body.source_document_id,
                user,
                project_mismatch_status=status.HTTP_400_BAD_REQUEST,
                project_mismatch_detail="Source document belongs to a different project",
            )
            if body.materialized_text is None:
                seeded_text = _document_text(session, source_doc.id)

        actor_id = parse_actor(user)
        if source_doc is not None:
            try:
                workspace = _add_source_workspace(
                    session,
                    project_id=project_id,
                    source_doc=source_doc,
                    actor_id=actor_id,
                    name=body.name,
                    description=body.description,
                    content_format=body.content_format,
                    materialized_text=seeded_text,
                    legacy_blocknote_json=body.legacy_blocknote_json,
                    settings_json=body.settings_json,
                )
            except WorkspaceSeedError as exc:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"failed to seed workspace docx blob: {exc}",
                ) from exc
        else:
            # No source document — request created a fresh workspace.
            # Force docx content_format so the editor renders through
            # Collabora; the legacy ``blocknote_json`` value is only
            # honored on rows that already exist with that shape.
            workspace = DocumentWorkspace(
                project_id=project_id,
                tenant_id=get_project_tenant_id(session, project_id),
                name=body.name or "Untitled document",
                description=body.description,
                content_format="docx",
                materialized_text=seeded_text,
                legacy_blocknote_json=body.legacy_blocknote_json or {},
                settings_json=body.settings_json or {},
                created_by=actor_id,
            )
            session.add(workspace)
            session.flush()
            # Seed a v1 docx blob via pandoc (no source means no
            # source_bytes fast path) and capture the asset_versions
            # row labeled "initial" so the user can always restore the
            # empty starting state.
            try:
                seed_initial_docx(
                    session,
                    workspace,
                    source_doc=None,
                    seed_markdown=seeded_text,
                    actor_id=actor_id,
                    label="initial",
                )
            except WorkspaceSeedError as exc:
                raise HTTPException(
                    status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                    detail=f"failed to seed workspace docx blob: {exc}",
                ) from exc
        publish_and_persist(
            session,
            build_domain_event(
                verb="document_workspace.create",
                asset_kind=AssetKind.DOCUMENT_WORKSPACE.value,
                asset_id=workspace.id,
                project_id=project_id,
                actor_id=actor_id,
                payload={"source_document_id": str(source_doc.id) if source_doc else None},
            ),
        )
        publish_asset_created(
            session,
            asset_kind=AssetKind.DOCUMENT_WORKSPACE,
            asset_id=workspace.id,
            project_id=project_id,
            tenant_id=workspace.tenant_id,
            actor_id=actor_id,
            payload={
                "name": workspace.name,
                "source_document_id": str(source_doc.id) if source_doc else None,
            },
        )
        session.commit()
        session.refresh(workspace)
        return DocumentWorkspaceRead.model_validate(workspace)


@project_router.post(
    "/open-source/{source_document_id}",
    response_model=DocumentWorkspaceRead,
)
def open_document_workspace_for_source(
    project_id: uuid.UUID,
    source_document_id: uuid.UUID,
    request: Request,
    user: AuthUser = Depends(get_current_user),
) -> DocumentWorkspaceRead:
    """Open the one mutable workspace for a source document.

    This endpoint centralizes the duplicate-prevention decision so the
    audit log records whether we reused an active workspace, restored an
    archived one, or created a new derivative.
    """
    with get_session() as session:
        verify_project_capability(
            session,
            project_id,
            user,
            "asset.write.content",
            detail="Project not found",
        )
        verify_project_irb_active(
            session,
            project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        source_doc = _source_document_for_workspace(
            session,
            project_id,
            source_document_id,
            user,
        )

        existing = session.scalars(
            select(DocumentWorkspace)
            .where(col(DocumentWorkspace.project_id) == project_id)
            .where(DocumentWorkspace.source_document_id == source_document_id)
            .order_by(
                col(DocumentWorkspace.archived_at).is_not(None).asc(),
                col(DocumentWorkspace.updated_at).desc(),
            )
        ).first()
        actor_id = parse_actor(user)
        if existing is not None:
            decision = "existing_active"
            if existing.archived_at is not None:
                # "Just open the doc" un-archives the workspace, which is a
                # mutation like any other: from inside a branch it reached the
                # flush guard on a Main-owned row. The lifecycle helper forks
                # into the branch and records the un-archive in one step.
                existing = apply_asset_lifecycle(
                    session,
                    kind=AssetKind.DOCUMENT_WORKSPACE,
                    asset_id=existing.id,
                    project_id=project_id,
                    action="restore",
                    actor_id=actor_id,
                ).asset
                publish_and_persist(
                    session,
                    build_domain_event(
                        verb="asset.restore",
                        asset_kind=AssetKind.DOCUMENT_WORKSPACE.value,
                        asset_id=existing.id,
                        project_id=project_id,
                        actor_id=actor_id,
                        payload={"source_document_id": str(source_document_id)},
                    ),
                )
                session.commit()
                session.refresh(existing)
                record_event(
                    session=session,
                    event_type="asset.restore",
                    actor=user,
                    target_type=AssetKind.DOCUMENT_WORKSPACE.value,
                    target_id=str(existing.id),
                    ip_address=request.client.host if request.client else None,
                    user_agent=request.headers.get("user-agent"),
                    details={
                        "decision": "restored_by_source_open",
                        "project_id": str(project_id),
                        "source_document_id": str(source_document_id),
                    },
                )
                decision = "restored_archived"
            _audit_source_open(
                session,
                request,
                user,
                decision=decision,
                workspace_id=existing.id,
                project_id=project_id,
                source_document_id=source_document_id,
            )
            return DocumentWorkspaceRead.model_validate(existing)

        try:
            workspace = _add_source_workspace(
                session,
                project_id=project_id,
                source_doc=source_doc,
                actor_id=actor_id,
                name=None,
            )
        except WorkspaceSeedError as exc:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail=f"failed to seed workspace docx blob: {exc}",
            ) from exc
        publish_and_persist(
            session,
            build_domain_event(
                verb="document_workspace.create",
                asset_kind=AssetKind.DOCUMENT_WORKSPACE.value,
                asset_id=workspace.id,
                project_id=project_id,
                actor_id=actor_id,
                payload={"source_document_id": str(source_doc.id)},
            ),
        )
        publish_asset_created(
            session,
            asset_kind=AssetKind.DOCUMENT_WORKSPACE,
            asset_id=workspace.id,
            project_id=project_id,
            tenant_id=workspace.tenant_id,
            actor_id=actor_id,
            payload={"name": workspace.name, "source_document_id": str(source_doc.id)},
        )
        session.commit()
        session.refresh(workspace)
        _audit_source_open(
            session,
            request,
            user,
            decision="created",
            workspace_id=workspace.id,
            project_id=project_id,
            source_document_id=source_document_id,
        )
        return DocumentWorkspaceRead.model_validate(workspace)


@project_router.get("", response_model=list[DocumentWorkspaceRead])
def list_document_workspaces(
    project_id: uuid.UUID,
    include_archived: bool = Query(default=False),
    source_document_id: uuid.UUID | None = Query(default=None),
    include_body: bool = Query(default=True),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> list[DocumentWorkspaceRead]:
    with get_session() as session:
        verify_project_capability(session, project_id, user, "asset.read.metadata")
        project = session.get(Project, project_id)
        if project is None:
            raise HTTPException(status_code=404, detail="Project not found")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=(
                ProjectPolicyOperation.ASSET_READ_CONTENT
                if include_body
                else ProjectPolicyOperation.ASSET_READ_METADATA
            ),
        )
        if source_document_id is not None:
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
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Source document not found",
                )
        stmt = (
            select(DocumentWorkspace)
            .where(
                col(DocumentWorkspace.project_id) == project_id,
            )
            .order_by(col(DocumentWorkspace.updated_at).desc())
        )
        if not include_archived:
            stmt = stmt.where(col(DocumentWorkspace.archived_at).is_(None))
        if source_document_id is not None:
            stmt = stmt.where(DocumentWorkspace.source_document_id == source_document_id)
        stmt = stmt.limit(limit).offset(offset)
        if include_body:
            return [DocumentWorkspaceRead.model_validate(row) for row in session.scalars(stmt)]

        summary_columns: list[Any] = [
            DocumentWorkspace.id,
            DocumentWorkspace.project_id,
            DocumentWorkspace.name,
            DocumentWorkspace.description,
            DocumentWorkspace.source_document_id,
            DocumentWorkspace.source_document_version_id,
            DocumentWorkspace.content_format,
            DocumentWorkspace.settings_json,
            DocumentWorkspace.blob_key,
            DocumentWorkspace.blob_etag,
            DocumentWorkspace.format,
            DocumentWorkspace.size_bytes,
            DocumentWorkspace.created_by,
            DocumentWorkspace.created_at,
            DocumentWorkspace.updated_at,
            DocumentWorkspace.archived_at,
        ]
        summary_project_filter: Any = DocumentWorkspace.project_id == project_id
        summary_stmt = (
            sa.select(*summary_columns)
            .where(summary_project_filter)
            .order_by(col(DocumentWorkspace.updated_at).desc())
        )
        if not include_archived:
            summary_stmt = summary_stmt.where(col(DocumentWorkspace.archived_at).is_(None))
        if source_document_id is not None:
            summary_stmt = summary_stmt.where(
                col(DocumentWorkspace.source_document_id) == source_document_id
            )
        rows = session.execute(summary_stmt.limit(limit).offset(offset)).mappings()
        return [
            DocumentWorkspaceRead(
                id=row["id"],
                project_id=row["project_id"],
                name=row["name"],
                description=row["description"],
                source_document_id=row["source_document_id"],
                source_document_version_id=row["source_document_version_id"],
                content_format=row["content_format"],
                materialized_text="",
                legacy_blocknote_json={},
                settings_json=row["settings_json"] or {},
                blob_key=row["blob_key"],
                blob_etag=row["blob_etag"],
                format=row["format"],
                size_bytes=row["size_bytes"],
                created_by=row["created_by"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
                archived_at=row["archived_at"],
            )
            for row in rows
        ]
