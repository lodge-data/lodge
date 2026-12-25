"""Shared helpers for manual citation routes."""

from __future__ import annotations

import uuid
from typing import Any

from fastapi import HTTPException, status

from backend.api.deps import (
    ProjectPolicyOperation,
    get_or_404,
    parse_actor,
    verify_asset_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.models.assets.edges import EMITTER_KIND_USER_DIRECT, AssetEdge
from backend.models.projects.projects import Project
from backend.modules.asset_locators import LocatorValidationError, validate_locator_references
from backend.modules.assets import AssetKind, model_for
from backend.modules.lineage.registry import citation_edge_type_names


def _require_owned_user_citation(
    *,
    session,
    edge_id: uuid.UUID,
    user: AuthUser,
) -> tuple[AssetEdge, Any, uuid.UUID]:
    actor_id = parse_actor(user)
    edge = get_or_404(session, AssetEdge, edge_id, "Citation not found")
    try:
        downstream_kind = AssetKind(edge.downstream_kind)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Citation points at a deprecated asset kind",
        ) from exc
    downstream_asset = get_or_404(
        session,
        model_for(downstream_kind),
        edge.downstream_id,
        "Citation's citing asset is missing",
    )
    authz = verify_asset_capability(
        session,
        project_id=downstream_asset.project_id,
        asset_kind=downstream_kind,
        asset_id=downstream_asset.id,
        user=user,
        required_capability="asset.write.content",
        detail="Citation not found",
    )
    project = get_or_404(session, Project, authz.project_id, "Citation not found")
    try:
        upstream_kind = AssetKind(edge.upstream_kind)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="Citation not found") from exc
    verify_asset_capability(
        session,
        project_id=project.id,
        asset_kind=upstream_kind,
        asset_id=edge.upstream_id,
        user=user,
        required_capability="asset.read.metadata",
        detail="Citation not found",
    )
    verify_project_irb_active(
        session,
        downstream_asset.project_id,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
    )
    verify_project_export_controls(
        session,
        downstream_asset.project_id,
        user,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
    )
    allowed = citation_edge_type_names(session, tenant_id=project.tenant_id)
    if edge.edge_type not in allowed:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Citation not found",
        )
    if edge.emitter_kind != EMITTER_KIND_USER_DIRECT or edge.created_by != actor_id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Only citations you created can be edited or deleted",
        )
    return edge, project, actor_id


def set_target_locator_metadata(
    metadata: dict[str, Any] | None,
    locator: dict[str, Any] | None,
) -> dict[str, Any] | None:
    next_metadata = dict(metadata or {})
    if locator is None:
        next_metadata.pop("target_locator", None)
    else:
        next_metadata["target_locator"] = locator
    return next_metadata or None


def validate_citation_locator(
    session,
    *,
    kind: AssetKind,
    asset_id: uuid.UUID,
    locator: dict[str, Any] | None,
    tenant_id: uuid.UUID | None,
    role: str,
) -> dict[str, Any] | None:
    try:
        return validate_locator_references(
            session,
            kind=kind,
            asset_id=asset_id,
            locator=locator,
            tenant_id=tenant_id,
            role=role,
        )
    except LocatorValidationError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc


__all__ = [
    "_require_owned_user_citation",
    "set_target_locator_metadata",
    "validate_citation_locator",
]
