"""Share-safe asset payload construction."""

from __future__ import annotations

import uuid

from sqlmodel import Session

from backend.modules.assets.registry import model_for


def build_share_payload(session: Session, asset_kind: str, asset_id: uuid.UUID) -> dict:
    """Build the share-safe payload by whitelist construction."""
    from backend.modules.assets.registry import get_kind

    info = get_kind(asset_kind)
    model = model_for(asset_kind)
    asset = session.get(model, asset_id)
    if asset is None:
        raise LookupError(f"asset {asset_kind}:{asset_id} not found")
    label = getattr(asset, info.name_column, None)
    if not isinstance(label, str) or not label:
        label = str(asset_id)

    payload: dict = {
        "label": label,
        "description": getattr(asset, "description", None),
    }

    if asset_kind == "published_dataset":
        from backend.models.assets.versions import AssetVersion

        payload["source_name_at_publish"] = getattr(asset, "source_name_at_publish", None)
        payload["source_type"] = getattr(asset, "source_type", None)
        payload["citation_metadata"] = getattr(asset, "citation_metadata", None)
        payload["parent_publication_id"] = getattr(asset, "parent_publication_id", None)
        payload["created_at"] = getattr(asset, "created_at", None)
        pinned_id = getattr(asset, "pinned_asset_version_id", None)
        if pinned_id is not None:
            version_row = session.get(AssetVersion, pinned_id)
            if version_row is not None:
                payload["pinned_version"] = {
                    "version_id": str(version_row.id),
                    "version_number": version_row.version_number,
                    "captured_at": version_row.created_at.isoformat(),
                    "asset_kind": version_row.asset_kind,
                    "label": version_row.label,
                }

    from backend.api.platform.branding_helpers import resolve_asset_tenant_branding

    payload["branding"] = resolve_asset_tenant_branding(session, asset)
    return payload


__all__ = ["build_share_payload"]
