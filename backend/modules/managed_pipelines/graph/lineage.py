"""Run-state and lineage helpers for managed pipeline graphs."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlmodel import Session, col, select

from backend.models.assets.edges import AssetEdge
from backend.models.assets.materializations import AssetMaterialization
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineNode,
    ManagedPipelineRun,
    ManagedPipelineRunNode,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.assets import AssetKind
from backend.modules.lineage.service import downstream_of, latest_materialization, upstream_of
from backend.modules.managed_pipelines.graph.common import (
    _ASSET_KIND_VALUES,
    _coerce_uuid,
    _node_asset_refs,
)
from backend.modules.managed_pipelines.service import run_nodes_for_run


def _latest_run_nodes(
    session: Session,
    definition: ManagedPipelineDefinition,
    project: Project,
) -> dict[str, dict[str, Any]]:
    run = session.exec(
        select(ManagedPipelineRun)
        .where(ManagedPipelineRun.definition_id == definition.id)
        .order_by(col(ManagedPipelineRun.created_at).desc())
        .limit(1)
    ).first()
    if run is None:
        return {}
    run_nodes = run_nodes_for_run(session, run.id)
    datatable_ids = _datatable_ids_from_run_nodes(run_nodes)
    datatables = _datatable_lookup(session, datatable_ids=datatable_ids, project=project)
    return {
        node.node_key: {
            "run_id": str(run.id),
            "run_status": run.status,
            "node_status": node.status,
            "completed_at": node.completed_at,
            "counts": node.counts or {},
            "output_assets": _enriched_output_assets(
                node.output_assets or [],
                datatables=datatables,
            ),
        }
        for node in run_nodes
    }


def _datatable_ids_from_run_nodes(
    run_nodes: list[ManagedPipelineRunNode],
) -> set[uuid.UUID]:
    ids: set[uuid.UUID] = set()
    for node in run_nodes:
        for asset in node.output_assets or []:
            if not isinstance(asset, dict) or asset.get("asset_kind") != AssetKind.DATATABLE.value:
                continue
            asset_id = _coerce_uuid(asset.get("asset_id"))
            if asset_id is not None:
                ids.add(asset_id)
    return ids


def _datatable_lookup(
    session: Session,
    *,
    datatable_ids: set[uuid.UUID],
    project: Project,
) -> dict[uuid.UUID, DataTable]:
    if not datatable_ids:
        return {}
    rows = session.scalars(
        select(DataTable)
        .where(DataTable.tenant_id == project.tenant_id)
        .where(DataTable.project_id == project.id)
        .where(col(DataTable.id).in_(list(datatable_ids)))
    ).all()
    return {row.id: row for row in rows}


def _enriched_output_assets(
    output_assets: list[dict[str, Any]],
    *,
    datatables: dict[uuid.UUID, DataTable],
) -> list[dict[str, Any]]:
    enriched: list[dict[str, Any]] = []
    for asset in output_assets:
        if not isinstance(asset, dict):
            continue
        next_asset = dict(asset)
        if next_asset.get("asset_kind") == AssetKind.DATATABLE.value:
            asset_id = _coerce_uuid(next_asset.get("asset_id"))
            table = datatables.get(asset_id) if asset_id is not None else None
            if table is not None:
                raw_metadata = next_asset.get("metadata")
                metadata = dict(raw_metadata) if isinstance(raw_metadata, dict) else {}
                metadata.setdefault("display_name", table.display_name)
                metadata.setdefault("pg_table_name", table.pg_table_name)
                metadata.setdefault("row_count", table.row_count)
                metadata.setdefault("column_count", len(table.columns or []))
                next_asset["metadata"] = metadata
                next_asset.setdefault("display_name", table.display_name)
        enriched.append(next_asset)
    return enriched


def _lineage_refs(nodes: list[ManagedPipelineNode]) -> set[tuple[AssetKind, uuid.UUID]]:
    refs: set[tuple[AssetKind, uuid.UUID]] = set()
    for node in nodes:
        for ref in _node_asset_refs(node):
            kind = ref["asset_kind"]
            if kind not in _ASSET_KIND_VALUES:
                continue
            asset_id = _coerce_uuid(ref["asset_id"])
            if asset_id is None:
                continue
            refs.add((AssetKind(kind), asset_id))
    return refs


def _edge_asset_ref(kind: str, asset_id: uuid.UUID) -> tuple[AssetKind, uuid.UUID] | None:
    if kind not in _ASSET_KIND_VALUES:
        return None
    return AssetKind(kind), asset_id


def _edge_endpoint_refs(edges: list[AssetEdge]) -> set[tuple[AssetKind, uuid.UUID]]:
    refs: set[tuple[AssetKind, uuid.UUID]] = set()
    for edge in edges:
        upstream = _edge_asset_ref(edge.upstream_kind, edge.upstream_id)
        downstream = _edge_asset_ref(edge.downstream_kind, edge.downstream_id)
        if upstream is not None:
            refs.add(upstream)
        if downstream is not None:
            refs.add(downstream)
    return refs


def _direct_lineage_edges(
    session: Session,
    refs: set[tuple[AssetKind, uuid.UUID]],
    tenant_id: Optional[uuid.UUID],
) -> list[AssetEdge]:
    edges: dict[uuid.UUID, AssetEdge] = {}
    for kind, asset_id in refs:
        for edge in upstream_of(session, asset_kind=kind, asset_id=asset_id, tenant_id=tenant_id):
            edges[edge.id] = edge
        for edge in downstream_of(session, asset_kind=kind, asset_id=asset_id, tenant_id=tenant_id):
            edges[edge.id] = edge
    return sorted(edges.values(), key=lambda edge: (edge.created_at, edge.id))


def _latest_materializations(
    session: Session,
    refs: set[tuple[AssetKind, uuid.UUID]],
    tenant_id: Optional[uuid.UUID],
) -> dict[tuple[AssetKind, uuid.UUID], AssetMaterialization | None]:
    return {
        (kind, asset_id): latest_materialization(
            session,
            asset_kind=kind,
            asset_id=asset_id,
            tenant_id=tenant_id,
        )
        for kind, asset_id in refs
    }


def _materialization_rows(
    refs: set[tuple[AssetKind, uuid.UUID]],
    materializations: dict[tuple[AssetKind, uuid.UUID], AssetMaterialization | None],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for kind, asset_id in sorted(refs, key=lambda item: (item[0].value, str(item[1]))):
        event = materializations.get((kind, asset_id))
        rows.append(
            {
                "asset_kind": kind.value,
                "asset_id": str(asset_id),
                "latest_materialized_at": event.emitted_at if event else None,
                "materialization_event_id": str(event.id) if event else None,
                "metadata_json": event.metadata_json if event else None,
            }
        )
    return rows


def _stale_lineage_warnings(
    *,
    node_refs: set[tuple[AssetKind, uuid.UUID]],
    lineage_edges: list[AssetEdge],
    materializations: dict[tuple[AssetKind, uuid.UUID], AssetMaterialization | None],
) -> list[dict[str, Any]]:
    warnings: list[dict[str, Any]] = []
    for edge in lineage_edges:
        downstream_ref = _edge_asset_ref(edge.downstream_kind, edge.downstream_id)
        upstream_ref = _edge_asset_ref(edge.upstream_kind, edge.upstream_id)
        if downstream_ref is None or upstream_ref is None or downstream_ref not in node_refs:
            continue
        upstream_event = materializations.get(upstream_ref)
        downstream_event = materializations.get(downstream_ref)
        if upstream_event is None:
            continue
        is_stale = (
            downstream_event is None or upstream_event.emitted_at > downstream_event.emitted_at
        )
        if not is_stale:
            continue
        warnings.append(
            {
                "code": "stale_upstream",
                "upstream_kind": edge.upstream_kind,
                "upstream_id": str(edge.upstream_id),
                "downstream_kind": edge.downstream_kind,
                "downstream_id": str(edge.downstream_id),
                "upstream_materialized_at": upstream_event.emitted_at,
                "downstream_materialized_at": (
                    downstream_event.emitted_at if downstream_event is not None else None
                ),
                "message": (
                    f"{edge.downstream_kind} {edge.downstream_id} is older than "
                    f"upstream {edge.upstream_kind} {edge.upstream_id}"
                ),
            }
        )
    return warnings


__all__ = [
    "_direct_lineage_edges",
    "_edge_endpoint_refs",
    "_latest_materializations",
    "_latest_run_nodes",
    "_lineage_refs",
    "_materialization_rows",
    "_stale_lineage_warnings",
]
