"""Project-level asset pin endpoints.

Pins surface a curated set of assets in a sticky section above the
project workspace gallery. Distinct from :class:`UserAssetBookmark`
(per-user star) — pins are a project-scoped, shared signal that every
member sees.

Routes scoped under ``/projects/{project_id}/pins``. Access follows
the existing owner-or-admin rule via :func:`verify_project_access`.
"""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_access,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.models.projects.asset_pins import (
    ProjectAssetPin,
    ProjectAssetPinCreate,
    ProjectAssetPinRead,
    ProjectAssetPinUpdate,
)
from backend.modules.assets import AssetKind
from backend.modules.assets.descriptor import AssetDescriptor
from backend.modules.assets.workspace_service import list_pinned_project_assets
from backend.modules.ontology.entity_survivors import fold_targets, ids_answering_for

project_router = APIRouter(prefix="/projects/{project_id}/pins", tags=["pins"])


def _serialize(pin: ProjectAssetPin) -> ProjectAssetPinRead:
    return ProjectAssetPinRead.model_validate(pin)


def _next_sort_order(session, project_id: uuid.UUID) -> int:
    last = session.scalars(
        select(ProjectAssetPin)
        .where(ProjectAssetPin.project_id == project_id)
        .order_by(col(ProjectAssetPin.sort_order).desc())
        .limit(1)
    ).first()
    return (last.sort_order + 1) if last is not None else 0


def _pin_or_404(
    session,
    project_id: uuid.UUID,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
) -> ProjectAssetPin:
    pin = session.scalars(
        select(ProjectAssetPin)
        .where(ProjectAssetPin.project_id == project_id)
        .where(ProjectAssetPin.asset_kind == asset_kind.value)
        .where(ProjectAssetPin.asset_id == asset_id)
    ).first()
    if pin is None and asset_kind is AssetKind.ENTITY:
        # The list presents a pin held by a merged-away duplicate as the
        # survivor's, so the survivor's id reaches that pin to move or remove it.
        pin = session.scalars(
            select(ProjectAssetPin)
            .where(ProjectAssetPin.project_id == project_id)
            .where(ProjectAssetPin.asset_kind == asset_kind.value)
            .where(
                col(ProjectAssetPin.asset_id).in_(ids_answering_for(session, entity_id=asset_id))
            )
            .order_by(col(ProjectAssetPin.sort_order).asc(), col(ProjectAssetPin.created_at).asc())
        ).first()
    if pin is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Pin not found")
    return pin


@project_router.post(
    "",
    response_model=ProjectAssetPinRead,
    status_code=status.HTTP_201_CREATED,
)
def create_pin(
    project_id: uuid.UUID,
    body: ProjectAssetPinCreate,
    user: AuthUser = Depends(get_current_user),
) -> ProjectAssetPinRead:
    """Pin an asset to the project. Defaults sort_order to the next
    free slot; pass an explicit value to insert at a specific position
    (the frontend can reorder via the patch endpoint after)."""
    with get_session() as session:
        project = verify_project_access(session, project_id, user)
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
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=body.asset_kind,
            asset_id=body.asset_id,
            user=user,
            required_capability="asset.write.content",
            detail="Asset not found",
        )
        actor_id = parse_actor(user)
        sort_order = (
            body.sort_order
            if body.sort_order is not None
            else _next_sort_order(session, project_id)
        )
        pin = ProjectAssetPin(
            project_id=project_id,
            tenant_id=getattr(project, "tenant_id", None),
            asset_kind=body.asset_kind.value,
            asset_id=body.asset_id,
            sort_order=sort_order,
            created_by=actor_id,
        )
        session.add(pin)
        try:
            session.flush()
        except IntegrityError:
            session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This asset is already pinned",
            ) from None
        session.commit()
        session.refresh(pin)
        return _serialize(pin)


@project_router.get("", response_model=list[ProjectAssetPinRead])
def list_pins(
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> list[ProjectAssetPinRead]:
    """List raw pin rows ordered by sort_order.

    Use ``GET /descriptors`` below for the materialized descriptor
    view that the gallery consumes. This endpoint is for callers that
    just need pin metadata without the AssetDescriptor join. A pin on a
    merged-away entity is listed as the survivor's (once, preferring the
    survivor's own pin); a restricted duplicate keeps its own pin.
    """
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        rows = session.scalars(
            select(ProjectAssetPin)
            .where(ProjectAssetPin.project_id == project_id)
            .order_by(
                col(ProjectAssetPin.sort_order).asc(),
                col(ProjectAssetPin.created_at).asc(),
            )
        ).all()
        entity_ids = {row.asset_id for row in rows if row.asset_kind == AssetKind.ENTITY.value}
        target = (
            fold_targets(session, project_id=project_id, entity_ids=entity_ids)
            if entity_ids
            else {}
        )
        presented: dict[tuple[str, uuid.UUID], ProjectAssetPinRead] = {}
        for row in rows:
            is_entity = row.asset_kind == AssetKind.ENTITY.value
            asset_id = target.get(row.asset_id, row.asset_id) if is_entity else row.asset_id
            key = (row.asset_kind, asset_id)
            if key not in presented or row.asset_id == asset_id:
                presented[key] = _serialize(row).model_copy(update={"asset_id": asset_id})
        return list(presented.values())


@project_router.get("/descriptors", response_model=list[AssetDescriptor])
def list_pinned_descriptors(
    project_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> list[AssetDescriptor]:
    """Return the project's pinned assets as descriptors in pin order.

    The gallery loads this in parallel with the main asset list and
    renders it as a sticky pinned section above the grouped/flat
    body. Pins referencing hard-deleted assets are silently skipped.
    """
    with get_session() as session:
        verify_project_access(session, project_id, user, capability="asset.read.metadata")
        verify_project_export_controls(
            session,
            project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )
        return list_pinned_project_assets(session, project_id)


@project_router.patch("/{asset_kind}/{asset_id}", response_model=ProjectAssetPinRead)
def update_pin(
    project_id: uuid.UUID,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    body: ProjectAssetPinUpdate,
    user: AuthUser = Depends(get_current_user),
) -> ProjectAssetPinRead:
    """Update a pin's sort_order to reposition it within the pinned section."""
    with get_session() as session:
        verify_project_access(session, project_id, user)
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
        pin = _pin_or_404(session, project_id, asset_kind, asset_id)
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=asset_kind,
            asset_id=asset_id,
            user=user,
            required_capability="asset.write.content",
            detail="Pin not found",
        )
        pin.sort_order = body.sort_order
        session.add(pin)
        session.commit()
        session.refresh(pin)
        return _serialize(pin)


@project_router.delete("/{asset_kind}/{asset_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_pin(
    project_id: uuid.UUID,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    user: AuthUser = Depends(get_current_user),
) -> None:
    """Remove an asset from the project's pinned section."""
    with get_session() as session:
        verify_project_access(session, project_id, user)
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
        pin = _pin_or_404(session, project_id, asset_kind, asset_id)
        verify_asset_capability(
            session,
            project_id=project_id,
            asset_kind=asset_kind,
            asset_id=asset_id,
            user=user,
            required_capability="asset.write.content",
            detail="Pin not found",
        )
        session.delete(pin)
        session.commit()
