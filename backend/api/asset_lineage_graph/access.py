"""Access checks shared by asset lineage graph helpers."""

from __future__ import annotations

from fastapi import HTTPException, status

from backend.api.deps import (
    ProjectPolicyOperation,
    parse_actor,
    verify_asset_capability,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.modules.assets import AssetKind


def _verify_origin_asset_access(session, *, kind: AssetKind, asset, user: AuthUser):
    if kind is AssetKind.CONVERSATION and asset.user_id != parse_actor(user):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found")
    if kind in {AssetKind.ONTOLOGY_STUDIO, AssetKind.MODEL_STUDIO}:
        project_id = asset.id
        verify_project_capability(
            session,
            project_id,
            user,
            "ontology.workspace.read" if kind == AssetKind.ONTOLOGY_STUDIO else "model.read",
        )
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        return project_id
    verify_asset_capability(
        session,
        project_id=asset.project_id,
        asset_kind=kind,
        asset_id=asset.id,
        user=user,
        required_capability="asset.read.metadata",
    )
    verify_project_export_controls(
        session,
        asset.project_id,
        user,
        operation=ProjectPolicyOperation.ASSET_READ_METADATA,
    )

    return asset.project_id
