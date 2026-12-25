"""Real unrestricted endpoints for native lineage graph fixtures."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlmodel import Session

from backend.models.assets.edges import AssetEdge
from backend.models.assets.materializations import AssetMaterialization
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.assets.registry import get_kind


def ensure_endpoint(session, kind, asset_id, tenant_id):
    model = get_kind(kind).model_loader()
    if session.get(model, asset_id) is not None:
        return
    projects = session.info.setdefault("staleness_projects", {})
    if tenant_id not in projects:
        project = Project(
            name="Lineage fixture",
            tenant_id=tenant_id,
            owner_id=session.info["staleness_owner_id"],
        )
        session.add(project)
        session.flush()
        projects[tenant_id] = project.id
    values = {
        AssetKind.DOCUMENT: {"title": "Source", "source_path": f"source/{asset_id}"},
        AssetKind.DATATABLE: {"display_name": "Table", "pg_table_name": f"t_{asset_id.hex}"},
        AssetKind.CONNECTOR: {"connector_type": "google_drive", "credentials_encrypted": "fixture"},
        AssetKind.ENTITY: {"entity_type": "Thing", "canonical_name": "Result"},
        AssetKind.TRANSFORM: {"display_name": f"Step {asset_id}", "kind": "python"},
    }[kind]
    session.add(model(id=asset_id, tenant_id=tenant_id, project_id=projects[tenant_id], **values))
    session.flush()


def _mat(
    session: Session,
    kind: AssetKind,
    asset_id: uuid.UUID,
    emitted_at: datetime,
    tenant_id: uuid.UUID | None = None,
) -> None:
    ensure_endpoint(session, kind, asset_id, tenant_id)
    session.add(
        AssetMaterialization(
            tenant_id=tenant_id,
            asset_kind=kind.value,
            asset_id=asset_id,
            emitted_at=emitted_at,
        )
    )


def _edge(
    session: Session,
    up: tuple[AssetKind, uuid.UUID],
    down: tuple[AssetKind, uuid.UUID],
    tenant_id: uuid.UUID | None = None,
) -> None:
    ensure_endpoint(session, up[0], up[1], tenant_id)
    ensure_endpoint(session, down[0], down[1], tenant_id)
    session.add(
        AssetEdge(
            tenant_id=tenant_id,
            upstream_kind=up[0].value,
            upstream_id=up[1],
            downstream_kind=down[0].value,
            downstream_id=down[1],
            edge_type="produces",
        )
    )
