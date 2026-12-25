"""Lineage bundle response assembly."""

from __future__ import annotations

import uuid

from fastapi import HTTPException
from fastapi.responses import Response

from backend.api.asset_lineage_graph.access import _verify_origin_asset_access
from backend.api.deps import get_or_404, get_session
from backend.core.auth.base import AuthUser
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind, model_for
from backend.modules.lineage.bundle import build_bundle
from backend.modules.permissions.data_access.export_admission import (
    require_document_export,
    require_export,
)


def build_lineage_bundle_response(
    *,
    kind: AssetKind,
    asset_id: uuid.UUID,
    depth: int,
    max_bytes: int,
    user: AuthUser,
) -> Response:
    if kind == AssetKind.ONTOLOGY_STUDIO:
        raise HTTPException(405, "Export it from the Data Map instead")
    with get_session() as session:
        asset = get_or_404(session, model_for(kind), asset_id, "Asset not found")
        origin_project_id = _verify_origin_asset_access(session, kind=kind, asset=asset, user=user)
        project = get_or_404(session, Project, origin_project_id, "Asset not found")
        # Entity JSON contains only fields admitted by its canonical renderer.
        # Original byte payloads require complete admission.
        if kind == AssetKind.DOCUMENT:
            require_document_export(session, project.id, asset_id)
        elif kind not in {AssetKind.MODEL_STUDIO, AssetKind.ONTOLOGY_STUDIO}:
            require_export(
                session,
                project.id,
                kind,
                asset_id,
                properties=() if kind == AssetKind.ENTITY else None,
            )

        bundle = build_bundle(
            session,
            origin_kind=kind,
            origin_id=asset_id,
            user=user,
            project_id=project.id,
            tenant_id=project.tenant_id,
            depth=depth,
            max_bytes=max_bytes,
        )

    filename = f"{kind.value}-{asset_id}-lineage-bundle.zip"
    headers = {
        "Content-Disposition": f'attachment; filename="{filename}"',
        "X-Bundle-Asset-Count": str(bundle.asset_count),
        "X-Bundle-Edge-Count": str(bundle.edge_count),
        "X-Bundle-Truncated": "1" if bundle.truncated else "0",
    }
    return Response(
        content=bundle.content,
        media_type="application/zip",
        headers=headers,
    )
