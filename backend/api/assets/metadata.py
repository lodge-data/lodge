"""Polymorphic asset metadata mutations.

These routes cover small cross-kind metadata edits whose storage details
are already declared in the asset registry. Domain-specific edit routes
still own rich payloads; this module handles the shared "rename the
asset label" operation used by asset info pages and the workspace list.
"""

from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_or_404,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.ops.audit_log import record_event
from backend.modules.assets import AssetKind, get_kind, model_for
from backend.modules.events.bus import build_domain_event, publish_and_persist

router = APIRouter(prefix="/assets", tags=["assets"])
logger = logging.getLogger(__name__)

_NON_RENAMABLE_KINDS = {
    AssetKind.CONVERSATION,
    AssetKind.PUBLISHED_DATASET,
}


class AssetRenameRequest(BaseModel):
    name: str = Field(min_length=1, max_length=1024)
    expected_name: str | None = None


class AssetRenameResponse(BaseModel):
    kind: AssetKind
    id: uuid.UUID
    name: str
    old_name: str
    renamed: bool


def _name_column_max_length(model: type, column_name: str) -> int | None:
    attr = getattr(model, column_name, None)
    prop = getattr(attr, "property", None)
    columns = getattr(prop, "columns", None)
    if not columns:
        return None
    column_type = getattr(columns[0], "type", None)
    return getattr(column_type, "length", None)


@router.patch(
    "/{kind}/{asset_id}/name",
    response_model=AssetRenameResponse,
    status_code=status.HTTP_200_OK,
)
def rename_asset(
    request: Request,
    kind: AssetKind,
    asset_id: uuid.UUID,
    body: AssetRenameRequest,
    user: AuthUser = Depends(get_current_user),
) -> AssetRenameResponse:
    info = get_kind(kind)
    if not info.gallery_visible or kind in _NON_RENAMABLE_KINDS:
        raise HTTPException(
            status_code=status.HTTP_405_METHOD_NOT_ALLOWED,
            detail=f"{info.display_name} cannot be renamed",
        )

    new_name = body.name.strip()
    if not new_name:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Name is required",
        )

    model = model_for(kind)
    max_length = _name_column_max_length(model, info.name_column)
    if max_length is not None and len(new_name) > max_length:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Name must be {max_length} characters or fewer",
        )

    with get_session() as session:
        asset = get_or_404(session, model, asset_id, "Asset not found")
        project_id = getattr(asset, "project_id", None)
        if project_id is None:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Asset not found",
            )
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=kind,
            asset_id=asset_id,
            user=user,
            required_capability="asset.write.content",
            detail="Asset not found",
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

        actor_id = parse_actor(user)
        session.refresh(asset, with_for_update=True)
        old_name = str(getattr(asset, info.name_column))
        if body.expected_name is not None and body.expected_name != old_name:
            raise HTTPException(
                status_code=409, detail="The name changed. Refresh before renaming."
            )
        if old_name == new_name:
            return AssetRenameResponse(
                kind=kind,
                id=asset_id,
                name=old_name,
                old_name=old_name,
                renamed=False,
            )

        setattr(asset, info.name_column, new_name)
        session.add(asset)
        if kind == AssetKind.APP_WORKSPACE:
            from backend.modules.public_apps.service import live_publication

            publication = live_publication(session, asset.id)
            if publication is not None:
                publication.display_name = new_name
                session.add(publication)
        profile_projection_run_id: uuid.UUID | None = None
        profile_value_fingerprints: dict[str, dict[str, object]] | None = None
        if kind == AssetKind.ENTITY:
            from backend.modules.ontology.entity_profiles.manual_edits import (
                record_manual_profile_edit,
            )
            from backend.modules.ontology.entity_profiles.service import (
                preserve_entity_profile_display_name_override,
            )

            preserve_entity_profile_display_name_override(
                session,
                asset,
                actor_id=actor_id,
            )
            profile_projection_run_id, profile_value_fingerprints = record_manual_profile_edit(
                session,
                entity=asset,
                actor_id=actor_id,
                actor_email=user.email,
                previous_display_name=old_name,
                display_name=new_name,
            )
        if kind == AssetKind.TRANSFORM:
            from backend.modules.versions import TransformSnapshotError, snapshot_transform

            asset.version = (getattr(asset, "version", None) or 1) + 1
            session.flush()
            try:
                snapshot_transform(
                    session,
                    asset.id,
                    label="rename",
                    actor_id=actor_id,
                )
            except TransformSnapshotError as exc:
                logger.exception("failed to capture rename snapshot for transform %s", asset.id)
                raise HTTPException(status_code=500, detail="snapshot failed") from exc
        publish_and_persist(
            session,
            build_domain_event(
                verb="asset.renamed",
                asset_kind=kind.value,
                asset_id=asset_id,
                project_id=project_id,
                actor_id=actor_id,
                payload={
                    "old_name": old_name,
                    "new_name": new_name,
                },
            ),
        )
        audit_details = {
            "project_id": str(project_id),
            "old_name": old_name,
            "new_name": new_name,
            "projection_run_id": (
                str(profile_projection_run_id) if profile_projection_run_id is not None else None
            ),
            "value_fingerprints": profile_value_fingerprints,
        }
        if kind != AssetKind.ENTITY:
            session.commit()
        record_event(
            session=session,
            event_type="asset.rename",
            actor=user,
            target_type=kind.value,
            target_id=str(asset_id),
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details=audit_details,
            required=kind == AssetKind.ENTITY,
        )

        return AssetRenameResponse(
            kind=kind,
            id=asset_id,
            name=new_name,
            old_name=old_name,
            renamed=True,
        )
