"""Document workspace version routes."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.api.document_workspaces.helpers import _verify_workspace
from backend.core.auth.base import AuthUser
from backend.models.assets.versions import AssetVersionRead, AssetVersionSummary
from backend.models.documents.workspaces import DocumentWorkspaceRead
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.versions import (
    AssetVersionNotFoundError,
    RestoreError,
    build_document_workspace_snapshot,
    build_version_diff_response,
    count_versions,
    create_version,
    get_version,
    list_versions,
    restore_document_workspace_content,
)

router = APIRouter()


@router.post("/{workspace_id}/versions", response_model=AssetVersionRead)
def snapshot_document_workspace(
    workspace_id: uuid.UUID,
    label: str | None = Query(default=None, max_length=256),
    user: AuthUser = Depends(get_current_user),
) -> AssetVersionRead:
    with get_session() as session:
        workspace = _verify_workspace(
            session, workspace_id, user, required_capability="asset.write.content"
        )
        version = create_version(
            session,
            AssetKind.DOCUMENT_WORKSPACE,
            workspace.id,
            build_document_workspace_snapshot(workspace),
            label=label,
            actor_id=parse_actor(user),
            tenant_id=workspace.tenant_id,
        )
        session.commit()
        session.refresh(version)
        return AssetVersionRead.model_validate(version)


@router.get("/{workspace_id}/versions", response_model=list[AssetVersionSummary])
def list_document_workspace_versions(
    workspace_id: uuid.UUID,
    offset: int = Query(default=0, ge=0),
    limit: int = Query(default=50, ge=1, le=200),
    user: AuthUser = Depends(get_current_user),
) -> list[AssetVersionSummary]:
    with get_session() as session:
        workspace = _verify_workspace(session, workspace_id, user)
        rows = list_versions(
            session,
            AssetKind.DOCUMENT_WORKSPACE,
            workspace.id,
            offset=offset,
            limit=limit,
        )
        return [AssetVersionSummary.model_validate(row) for row in rows]


@router.get("/{workspace_id}/versions/{version_id}", response_model=AssetVersionRead)
def get_document_workspace_version(
    workspace_id: uuid.UUID,
    version_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> AssetVersionRead:
    with get_session() as session:
        workspace = _verify_workspace(session, workspace_id, user)
        verify_project_export_controls(
            session,
            workspace.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        try:
            version = get_version(session, version_id)
        except AssetVersionNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Version not found",
            ) from exc
        if (
            version.asset_kind != AssetKind.DOCUMENT_WORKSPACE.value
            or version.asset_id != workspace.id
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Version not found",
            )
        return AssetVersionRead.model_validate(version)


@router.get("/{workspace_id}/versions/{before_id}/diff/{after_id}")
def diff_document_workspace_versions(
    workspace_id: uuid.UUID,
    before_id: uuid.UUID,
    after_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict:
    """Diff two snapshots of the same document workspace."""
    with get_session() as session:
        workspace = _verify_workspace(session, workspace_id, user)
        verify_project_export_controls(
            session,
            workspace.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_CONTENT,
        )
        return build_version_diff_response(
            session,
            asset_id=workspace.id,
            kind=AssetKind.DOCUMENT_WORKSPACE,
            before_id=before_id,
            after_id=after_id,
        )


@router.post(
    "/{workspace_id}/versions/{version_id}/restore",
    response_model=DocumentWorkspaceRead,
)
def restore_document_workspace_version(
    workspace_id: uuid.UUID,
    version_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> DocumentWorkspaceRead:
    """Restore a document workspace's editable content from a past snapshot."""
    with get_session() as session:
        workspace = _verify_workspace(
            session, workspace_id, user, required_capability="asset.write.content"
        )
        verify_project_irb_active(
            session,
            workspace.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        try:
            version = get_version(session, version_id)
        except AssetVersionNotFoundError as exc:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Version not found",
            ) from exc
        if (
            version.asset_kind != AssetKind.DOCUMENT_WORKSPACE.value
            or version.asset_id != workspace.id
        ):
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Version not found",
            )
        try:
            restored = restore_document_workspace_content(
                session,
                version_id,
                actor_id=parse_actor(user),
            )
        except RestoreError as exc:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=str(exc),
            ) from exc
        publish_and_persist(
            session,
            build_domain_event(
                verb="asset.restored",
                asset_kind=AssetKind.DOCUMENT_WORKSPACE.value,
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
        return DocumentWorkspaceRead.model_validate(restored)


@router.get("/{workspace_id}/versions-count")
def count_document_workspace_versions(
    workspace_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> dict[str, int]:
    with get_session() as session:
        workspace = _verify_workspace(session, workspace_id, user)
        return {
            "count": count_versions(
                session,
                AssetKind.DOCUMENT_WORKSPACE,
                workspace.id,
            )
        }
