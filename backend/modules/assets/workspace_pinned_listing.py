"""Pinned project-asset listing and descriptor enrichment."""

from __future__ import annotations

import uuid

import sqlalchemy as sa
from sqlmodel import Session, col

from backend.models.projects.projects import get_project_tenant_id
from backend.modules.assets.avatars import load_avatar_map
from backend.modules.assets.descriptor import AssetDescriptor
from backend.modules.assets.types import AssetKind
from backend.modules.assets.workspace_enrichment import (
    _load_thumbnail_hints,
    apply_workspace_avatars,
    apply_workspace_staleness,
    load_screenshot_map,
    load_tag_map,
    load_visible_project_asset_rows,
)
from backend.modules.assets.workspace_revision_visibility import (
    apply_entity_revision_aggregates,
)
from backend.modules.quality import quality_status_for_assets


def list_pinned_project_assets(
    session: Session,
    project_id: uuid.UUID,
) -> list[AssetDescriptor]:
    """Return visible pinned assets in their explicit project order."""
    from backend.models.projects.asset_pins import ProjectAssetPin

    # Imported here: the ontology package imports assets while it loads.
    from backend.modules.ontology.entity_survivors import fold_targets

    pin_rows = list(
        session.scalars(
            sa.select(ProjectAssetPin)
            .where(col(ProjectAssetPin.project_id) == project_id)
            .order_by(
                sa.asc(col(ProjectAssetPin.sort_order)),
                sa.asc(col(ProjectAssetPin.created_at)),
            )
        ).all()
    )
    if not pin_rows:
        return []

    # A pin on a merged-away entity presents the survivor, once even when the
    # survivor is pinned too. A restricted duplicate keeps its own pin.
    entity_ids = {pin.asset_id for pin in pin_rows if pin.asset_kind == AssetKind.ENTITY.value}
    target = (
        fold_targets(session, project_id=project_id, entity_ids=entity_ids) if entity_ids else {}
    )
    pinned_refs = list(
        dict.fromkeys(
            (
                pin.asset_kind,
                target.get(pin.asset_id, pin.asset_id)
                if pin.asset_kind == AssetKind.ENTITY.value
                else pin.asset_id,
            )
            for pin in pin_rows
        )
    )

    rows = load_visible_project_asset_rows(session, project_id, pinned_refs)
    if not rows:
        return []
    apply_entity_revision_aggregates(session, project_id, rows)

    refs = [(row["kind"], row["id"]) for row in rows]
    active_tenant = get_project_tenant_id(session, project_id)
    tag_map = load_tag_map(session, project_id, refs)
    quality_map = quality_status_for_assets(session, refs, tenant_id=active_tenant)
    thumb_map = _load_thumbnail_hints(session, refs)
    screenshot_map = load_screenshot_map(session, refs, project_id=project_id)
    avatar_map = load_avatar_map(session, refs, tenant_id=active_tenant)
    apply_workspace_staleness(session, project_id, rows, tenant_id=active_tenant)
    apply_workspace_avatars(session, project_id, rows, avatar_map)
    descriptors_by_ref: dict[tuple[str, uuid.UUID], AssetDescriptor] = {}
    for row in rows:
        ref = (row["kind"], row["id"])
        row["tags"] = tag_map.get(ref, [])
        quality_status = quality_map.get(ref)
        row["quality_status"] = quality_status.value if quality_status is not None else "no_rules"
        row["thumbnail"] = thumb_map.get(ref)
        screenshot = screenshot_map.get(ref)
        row["screenshot_url"] = screenshot[0] if screenshot else None
        row["screenshot_captured_at"] = screenshot[1] if screenshot else None
        descriptors_by_ref[ref] = AssetDescriptor.model_validate(row)

    return [
        descriptor for ref in pinned_refs if (descriptor := descriptors_by_ref.get(ref)) is not None
    ]


__all__ = ["list_pinned_project_assets"]
