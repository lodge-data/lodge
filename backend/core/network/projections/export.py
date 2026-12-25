"""Graph projection export boundary for future graph-query backends."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.logical_relationships import network_relationships_sql
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection


@dataclass(frozen=True)
class GraphProjectionSnapshot:
    manifest: dict[str, Any]
    nodes: list[dict[str, Any]]
    edges: list[dict[str, Any]]


def export_graph_projection_snapshot(
    session: Session,
    *,
    projection: NetworkGraphProjection,
) -> GraphProjectionSnapshot:
    """Return deterministic graph-DB-neutral rows for a fresh projection.

    Postgres remains the source of truth. Future graph database adapters should
    ingest this snapshot and record the imported graph_signature rather than
    reading arbitrary Lodge tables directly.
    """

    nodes = [
        _json_ready(dict(row))
        for row in session.execute(_nodes_sql(), {"projection_id": projection.id}).mappings().all()
    ]
    edges = [
        _json_ready(dict(row))
        for row in session.execute(_edges_sql(), {"projection_id": projection.id}).mappings().all()
    ]
    return GraphProjectionSnapshot(
        manifest={
            "project_id": str(projection.project_id),
            "tenant_id": str(projection.tenant_id) if projection.tenant_id else None,
            "projection_id": str(projection.id),
            "graph_signature": projection.graph_signature,
            "layout_algorithm": projection.layout_algorithm,
            "node_count": projection.node_count,
            "edge_count": projection.edge_count,
            "created_at": projection.created_at.isoformat() if projection.created_at else None,
            "updated_at": projection.updated_at.isoformat() if projection.updated_at else None,
        },
        nodes=nodes,
        edges=edges,
    )


def _nodes_sql():
    return text(
        """
        SELECT
            pn.entity_id,
            e.canonical_name AS label,
            e.entity_type,
            e.mention_count,
            pn.degree,
            pn.pagerank,
            pn.betweenness,
            pn.community,
            pn.lod_rank,
            pn.x,
            pn.y,
            e.confidence,
            e.review_status,
            e.source_asset_kind,
            e.source_asset_id
        FROM network_graph_projection_nodes pn
        JOIN entities e ON e.id = pn.entity_id
        WHERE pn.projection_id = :projection_id
          AND e.archived_at IS NULL
        ORDER BY pn.lod_rank ASC, pn.entity_id ASC
        """
    )


def _edges_sql():
    return text(
        f"""
        SELECT
            pe.relationship_id,
            pe.from_entity_id,
            pe.to_entity_id,
            source.canonical_name AS from_label,
            target.canonical_name AS to_label,
            source.entity_type AS from_entity_type,
            target.entity_type AS to_entity_type,
            pe.relationship_type,
            pe.lod_rank,
            pe.source_community,
            pe.target_community,
            pe.intra_community,
            rel.confidence,
            rel.review_status,
            rel.source_asset_kind,
            rel.source_asset_id,
            rel.valid_from,
            rel.valid_to
        FROM network_graph_projection_edges pe
        JOIN entities source ON source.id = pe.from_entity_id
        JOIN entities target ON target.id = pe.to_entity_id
        LEFT JOIN ({network_relationships_sql(projection_scope=True)}) rel
          ON rel.id = pe.relationship_id
        WHERE pe.projection_id = :projection_id
          AND source.archived_at IS NULL
          AND target.archived_at IS NULL
        ORDER BY pe.lod_rank ASC, pe.relationship_id ASC
        """
    )


def _json_ready(row: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in row.items():
        if isinstance(value, uuid.UUID):
            out[key] = str(value)
        elif isinstance(value, datetime):
            out[key] = value.isoformat()
        else:
            out[key] = value
    return out


__all__ = ["GraphProjectionSnapshot", "export_graph_projection_snapshot"]
