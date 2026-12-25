"""Whole-projection graph window loading."""

from __future__ import annotations

from collections import Counter
from typing import Any

from sqlmodel import Session

from backend.core.network.projections.contracts import ProjectedGraphWindow
from backend.core.network.projections.windows.loader_lookups import (
    _epoch_or_none,
    _relationship_edge_fields_lookup,
    _relationship_edge_metadata_lookup,
)
from backend.core.network.projections.windows.loader_queries import (
    _full_projection_edges_sql,
    _full_projection_nodes_sql,
)
from backend.core.network.projections.windows.loader_tile_policy import (
    operation_hidden_records,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.permissions.data_access.rules import AccessOperation


def _load_full_projected_graph_window(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    max_nodes: int,
    max_edges: int,
    compact: bool,
    operation: AccessOperation = "read",
) -> ProjectedGraphWindow:
    """Read every projected row the caller may read when the budget covers the graph.

    The governed session returns only readable nodes and edges; records
    ``operation`` (or a public read's ``embed``) refuses are dropped before
    anything is counted.
    """
    node_rows = session.execute(
        _full_projection_nodes_sql(), {"projection_id": projection.id}
    ).all()
    edge_rows = session.execute(
        _full_projection_edges_sql(),
        {"projection_id": projection.id, "max_edges": max_edges + 1},
    ).all()
    denied_ids, denied_relationships = operation_hidden_records(
        session,
        projection,
        entity_ids=[row.entity_id for row in node_rows],
        relationship_ids=[row.relationship_id for row in edge_rows],
        operation=operation,
    )

    nodes: list[Any] = []
    node_ids: set[str] = set()
    type_counts: Counter[str] = Counter()
    for row in node_rows:
        if row.entity_id in denied_ids:
            continue
        node_id = str(row.entity_id)
        node_ids.add(node_id)
        type_counts[row.entity_type] += 1
        if compact:
            nodes.append(
                [
                    node_id,
                    row.canonical_name or node_id,
                    row.entity_type,
                    row.mention_count or 0,
                    row.source_document_count or 0,
                    row.degree,
                    row.pagerank,
                    row.betweenness,
                    row.community,
                    row.x,
                    row.y,
                    row.lod_rank,
                ]
            )
        else:
            nodes.append(
                {
                    "id": node_id,
                    "label": row.canonical_name or node_id,
                    "entity_type": row.entity_type,
                    "mention_count": row.mention_count or 0,
                    "source_document_count": row.source_document_count or 0,
                    # Same wire shape as an edge's bounds: epoch seconds, None
                    # unbounded, so one client predicate hides either.
                    "valid_from": _epoch_or_none(row.valid_from),
                    "valid_to": _epoch_or_none(row.valid_to),
                    "metrics": {
                        "degree": row.degree,
                        "pagerank": row.pagerank,
                        "betweenness": row.betweenness,
                        "community": row.community,
                    },
                    "x": row.x,
                    "y": row.y,
                    "lod_rank": row.lod_rank,
                }
            )

    surviving_edges = [
        row
        for row in edge_rows
        if str(row.from_entity_id) in node_ids
        and str(row.to_entity_id) in node_ids
        and row.relationship_id not in denied_relationships
    ]
    visible_edges = surviving_edges[:max_edges]
    edge_fields = _relationship_edge_fields_lookup(
        session,
        [row.relationship_id for row in visible_edges],
        project_id=projection.project_id,
        tenant_id=projection.tenant_id,
        project_branch_id=projection.project_branch_id,
    )
    metadata = (
        _relationship_edge_metadata_lookup(
            session,
            [row.relationship_id for row in visible_edges],
            projection_id=projection.id,
        )
        if not compact
        else {}
    )
    edges: list[Any] = []
    relationship_type_counts: Counter[str] = Counter()
    for row in visible_edges:
        fields = edge_fields.get(row.relationship_id)
        if fields is None:
            continue
        source_id = str(row.from_entity_id)
        target_id = str(row.to_entity_id)
        relationship_type = row.relationship_type
        relationship_type_counts[relationship_type] += 1
        bounds = fields[1:]
        if compact:
            edges.append(
                [
                    str(row.relationship_id),
                    source_id,
                    target_id,
                    relationship_type,
                    len(edges),
                    row.source_community,
                    row.target_community,
                    row.intra_community,
                    bounds[0],
                    bounds[1],
                ]
            )
        else:
            edges.append(
                {
                    "id": str(row.relationship_id),
                    "source": source_id,
                    "target": target_id,
                    "relationship_type": relationship_type,
                    "lod_rank": len(edges),
                    "source_community": row.source_community,
                    "target_community": row.target_community,
                    "intra_community": row.intra_community,
                    "valid_from": bounds[0],
                    "valid_to": bounds[1],
                    **metadata.get(str(row.relationship_id), {}),
                }
            )

    return ProjectedGraphWindow(
        nodes=nodes,
        edges=edges,
        type_counts=dict(type_counts),
        relationship_type_counts=dict(relationship_type_counts),
        mode="ranked",
        max_nodes=max_nodes,
        max_edges=max_edges,
        has_more_nodes=False,
        has_more_edges=len(surviving_edges) > max_edges,
        center_entity_ids=(),
        hops=None,
        center_missing=False,
    )
