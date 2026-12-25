"""Asset resolution helpers for comment routes."""

from __future__ import annotations

import uuid
from typing import Optional

from fastapi import HTTPException, status


def resolve_asset_for_comment(
    session,
    asset_kind: str,
    asset_id: uuid.UUID,
) -> tuple[str, uuid.UUID, Optional[uuid.UUID]]:
    """Validate asset kind and read project/tenant ids from the asset row.

    Returns ``(canonical_kind, project_id, tenant_id)``. The tenant id
    propagates from the asset row so the comment row inherits its parent's
    tenant, matching the codebase tenant-binding invariant.
    """
    from backend.modules.assets.registry import AssetKind, model_for

    try:
        canonical_kind = AssetKind(asset_kind).value
        model = model_for(canonical_kind)
    except (KeyError, ValueError) as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"asset_kind {asset_kind!r} is not a known AssetKind",
        ) from exc
    asset = session.get(model, asset_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="asset not found")
    project_id = getattr(asset, "project_id", None)
    if not isinstance(project_id, uuid.UUID):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="asset is not project-scoped; not commentable",
        )
    tenant_id = getattr(asset, "tenant_id", None)
    if tenant_id is not None and not isinstance(tenant_id, uuid.UUID):
        tenant_id = None
    return canonical_kind, project_id, tenant_id
