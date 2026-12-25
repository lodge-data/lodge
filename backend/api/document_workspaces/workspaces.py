"""Document workspace read and update routes."""

from __future__ import annotations

import uuid
from typing import Any

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query
from sqlmodel import col

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_document_consent_active,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.document_workspaces.helpers import _verify_workspace
from backend.api.document_workspaces.schemas import DocumentWorkspaceSummaryRead
from backend.core.auth.base import AuthUser
from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, EmitterEnvelope
from backend.models.assets.provenance_operations import ORIGIN_HUMAN_AUTHORED
from backend.models.documents.workspaces import (
    DocumentWorkspace,
    DocumentWorkspaceRead,
    DocumentWorkspaceUpdate,
)
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.provenance.mutation_gateway import (
    UnitCoverageWrite,
    create_provenance_operation,
    document_text_units,
    replace_current_unit_provenance,
)

router = APIRouter()


@router.get("/{workspace_id}/summary", response_model=DocumentWorkspaceSummaryRead)
def get_document_workspace_summary(
    workspace_id: uuid.UUID,
    preview_chars: int = Query(default=1200, ge=0, le=5000),
    user: AuthUser = Depends(get_current_user),
) -> DocumentWorkspaceSummaryRead:
    with get_session() as session:
        summary_columns: list[Any] = [
            DocumentWorkspace.id,
            DocumentWorkspace.project_id,
            DocumentWorkspace.name,
            DocumentWorkspace.description,
            DocumentWorkspace.source_document_id,
            DocumentWorkspace.content_format,
            sa.func.substr(DocumentWorkspace.materialized_text, 1, preview_chars).label(
                "materialized_text_preview"
            ),
            sa.func.length(DocumentWorkspace.materialized_text).label("materialized_text_length"),
            DocumentWorkspace.created_at,
            DocumentWorkspace.updated_at,
            DocumentWorkspace.archived_at,
        ]
        stmt = sa.select(*summary_columns).where(col(DocumentWorkspace.id) == workspace_id)
        row = session.execute(stmt).mappings().one_or_none()
        if row is None:
            raise HTTPException(status_code=404, detail="Document workspace not found")
        verify_asset_capability(
            session,
            project_id=row["project_id"],
            asset_kind=AssetKind.DOCUMENT_WORKSPACE,
            asset_id=workspace_id,
            user=user,
            required_capability="asset.read.metadata",
            detail="Document workspace not found",
        )
        if row["source_document_id"] is not None:
            verify_document_consent_active(session, row["source_document_id"])
        verify_project_export_controls(
            session,
            row["project_id"],
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        return DocumentWorkspaceSummaryRead(
            id=row["id"],
            project_id=row["project_id"],
            name=row["name"],
            description=row["description"],
            source_document_id=row["source_document_id"],
            content_format=row["content_format"],
            materialized_text_preview=row["materialized_text_preview"] or "",
            materialized_text_length=int(row["materialized_text_length"] or 0),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            archived_at=row["archived_at"],
        )


@router.get("/{workspace_id}", response_model=DocumentWorkspaceRead)
def get_document_workspace(
    workspace_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> DocumentWorkspaceRead:
    with get_session() as session:
        workspace = _verify_workspace(session, workspace_id, user)
        verify_project_export_controls(
            session,
            workspace.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        return DocumentWorkspaceRead.model_validate(workspace)


@router.patch("/{workspace_id}", response_model=DocumentWorkspaceRead)
def update_document_workspace(
    workspace_id: uuid.UUID,
    body: DocumentWorkspaceUpdate,
    user: AuthUser = Depends(get_current_user),
) -> DocumentWorkspaceRead:
    with get_session() as session:
        workspace = _verify_workspace(
            session, workspace_id, user, required_capability="asset.write.content"
        )
        verify_project_irb_active(
            session,
            workspace.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        if body.name is not None:
            workspace.name = body.name
        if body.description is not None:
            workspace.description = body.description
        content_changed = body.materialized_text is not None or body.settings_json is not None
        operation = None
        if content_changed:
            operation = create_provenance_operation(
                session,
                target_kind=AssetKind.DOCUMENT_WORKSPACE,
                target_id=workspace.id,
                project_id=workspace.project_id,
                operation_type="user_edit",
                origin_class=ORIGIN_HUMAN_AUTHORED,
                emitter=EmitterEnvelope(
                    emitter_kind=EMITTER_KIND_USER_DIRECT,
                    user_id=parse_actor(user),
                    tool_name="document_workspace.patch",
                ),
                tenant_id=workspace.tenant_id,
                metadata_json={"route": "document_workspace.update"},
            )
        if body.materialized_text is not None:
            workspace.materialized_text = body.materialized_text
        if body.settings_json is not None:
            workspace.settings_json = body.settings_json
        session.add(workspace)
        if operation is not None:
            units: list[UnitCoverageWrite]
            if body.materialized_text is not None:
                units = document_text_units(body.materialized_text)
            else:
                units = [
                    UnitCoverageWrite(
                        unit_key="document:settings",
                        locator={},
                    )
                ]
            replace_current_unit_provenance(session, operation=operation, units=units)
        publish_and_persist(
            session,
            build_domain_event(
                verb="document_workspace.update",
                asset_kind=AssetKind.DOCUMENT_WORKSPACE.value,
                asset_id=workspace.id,
                project_id=workspace.project_id,
                actor_id=parse_actor(user),
                payload={},
            ),
        )
        session.commit()
        session.refresh(workspace)
        return DocumentWorkspaceRead.model_validate(workspace)
