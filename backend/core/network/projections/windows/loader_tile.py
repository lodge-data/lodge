"""Render-only viewport tile loading from persisted projection rows."""

from __future__ import annotations

from collections import Counter
from typing import Any, Sequence

from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections.contracts import ProjectedGraphWindow
from backend.core.network.projections.viewer_analysis import with_viewer_window_metrics
from backend.core.network.projections.windows.loader_edges import _projected_edges_between
from backend.core.network.projections.windows.loader_filters import _entity_property_clauses
from backend.core.network.projections.windows.loader_geo import load_geo_projected_graph_tile
from backend.core.network.projections.windows.loader_lookups import (
    _epoch_or_none,
    _relationship_valid_bounds_lookup,
)
from backend.core.network.projections.windows.loader_tile_policy import (
    filter_public_compact_window,
)
from backend.core.network.projections.windows.ranking import projected_spatial_node_rows
from backend.core.network.projections.windows.space import (
    SPACE_LNGLAT,
    SPACE_PROJECTION,
    Space,
)
from backend.core.ontology.logical_relationships import (
    with_selected_relationship_bounds_sql,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.ontology.property_filters import PropertyFilter


@with_viewer_window_metrics
def load_projected_graph_tile(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    bbox: tuple[float, float, float, float],
    max_nodes: int,
    max_edges: int,
    entity_types: list[str] | None = None,
    min_mention_count: int = 1,
    relationship_types: list[str] | None = None,
    property_filters: Sequence[PropertyFilter] | None = None,
    space: Space = SPACE_PROJECTION,
) -> ProjectedGraphWindow:
    """Load a render-only viewport tile from projection rows.

    Unlike the full graph window, this skips entity/profile hydration. It is
    for the GPU detail overlay: node ids/coordinates and edge endpoints are
    enough. Rows come from the caller's governed session, so records the
    caller may not read are never selected; a public read additionally drops
    embed-refused records before the tile is returned.
    """

    if space == SPACE_LNGLAT:
        # The geographic space never reaches the edge-driven tile below, in
        # any filter state. See loader_geo's module docstring: both-endpoints
        # selection and distance ranking are wrong on a map, not merely
        # suboptimal.
        return load_geo_projected_graph_tile(
            session,
            projection=projection,
            bbox=bbox,
            max_nodes=max_nodes,
            max_edges=max_edges,
            entity_types=entity_types,
            relationship_types=relationship_types,
            min_mention_count=min_mention_count,
            property_filters=property_filters,
        )

    entity_type_filter = {t for t in entity_types or [] if t}
    relationship_type_filter = {t for t in relationship_types or [] if t}
    property_clauses = _entity_property_clauses(
        session,
        projection=projection,
        property_filters=property_filters,
    )
    if (
        not entity_type_filter
        and not relationship_type_filter
        and not property_clauses
        and min_mention_count <= 1
    ):
        window = _load_unfiltered_projected_edge_tile(
            session,
            projection=projection,
            bbox=bbox,
            max_nodes=max_nodes,
            max_edges=max_edges,
        )
        return filter_public_compact_window(session, projection=projection, window=window)

    node_rows = projected_spatial_node_rows(
        session,
        projection=projection,
        bbox=bbox,
        max_nodes=max_nodes,
        entity_types=entity_type_filter,
        min_mention_count=min_mention_count,
        property_clauses=property_clauses,
    )
    has_more_nodes = projection.node_count > len(node_rows)
    if not node_rows:
        return ProjectedGraphWindow(
            nodes=[],
            edges=[],
            type_counts={},
            relationship_type_counts={},
            mode="spatial",
            max_nodes=max_nodes,
            max_edges=max_edges,
            has_more_nodes=has_more_nodes,
            has_more_edges=False,
        )

    edge_rows, has_more_edges = _projected_edges_between(
        session,
        projection=projection,
        entity_ids={row.entity_id for row in node_rows},
        max_edges=max_edges,
        relationship_types=relationship_type_filter,
    )
    nodes = [
        [
            str(row.entity_id),
            str(row.entity_id),
            "entity",
            1,
            0,
            row.degree,
            row.pagerank,
            row.betweenness,
            row.community,
            row.x,
            row.y,
            row.lod_rank,
            1,
        ]
        for row in node_rows
    ]
    relationship_type_counts: Counter[str] = Counter()
    edges = []
    valid_bounds = _relationship_valid_bounds_lookup(
        session, [row.relationship_id for row in edge_rows], projection_id=projection.id
    )
    for index, row in enumerate(edge_rows):
        relationship_type_counts[row.relationship_type] += 1
        bounds = valid_bounds.get(row.relationship_id, (None, None))
        edges.append(
            [
                str(row.relationship_id),
                str(row.from_entity_id),
                str(row.to_entity_id),
                row.relationship_type,
                index,
                row.source_community,
                row.target_community,
                row.intra_community,
                bounds[0],
                bounds[1],
            ]
        )

    return filter_public_compact_window(
        session,
        projection=projection,
        window=ProjectedGraphWindow(
            nodes=nodes,
            edges=edges,
            type_counts={"entity": len(nodes)},
            relationship_type_counts=dict(relationship_type_counts),
            mode="spatial",
            max_nodes=max_nodes,
            max_edges=max_edges,
            has_more_nodes=has_more_nodes,
            has_more_edges=has_more_edges,
        ),
    )


def _load_unfiltered_projected_edge_tile(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    bbox: tuple[float, float, float, float],
    max_nodes: int,
    max_edges: int,
) -> ProjectedGraphWindow:
    min_x, min_y, max_x, max_y = bbox
    rows = list(
        session.execute(
            text(
                with_selected_relationship_bounds_sql(
                    """
                SELECT
                    e.relationship_id,
                    e.from_entity_id,
                    e.to_entity_id,
                    e.relationship_type,
                    e.lod_rank AS edge_lod_rank,
                    e.source_community,
                    e.target_community,
                    e.intra_community,
                    source_node.degree AS source_degree,
                    source_node.pagerank AS source_pagerank,
                    source_node.betweenness AS source_betweenness,
                    source_node.community AS source_node_community,
                    source_node.x AS source_x,
                    source_node.y AS source_y,
                    source_node.lod_rank AS source_lod_rank,
                    target_node.degree AS target_degree,
                    target_node.pagerank AS target_pagerank,
                    target_node.betweenness AS target_betweenness,
                    target_node.community AS target_node_community,
                    target_node.x AS target_x,
                    target_node.y AS target_y,
                    target_node.lod_rank AS target_lod_rank,
                    (
                        ((source_node.x - target_node.x) * (source_node.x - target_node.x))
                        + ((source_node.y - target_node.y) * (source_node.y - target_node.y))
                    ) AS distance_sq
                FROM network_graph_projection_nodes AS source_node
                JOIN network_graph_projection_edges AS e
                    ON e.projection_id = source_node.projection_id
                    AND e.from_entity_id = source_node.entity_id
                JOIN network_graph_projection_nodes AS target_node
                    ON target_node.projection_id = e.projection_id
                    AND target_node.entity_id = e.to_entity_id
                WHERE source_node.projection_id = :projection_id
                    AND source_node.x BETWEEN :min_x AND :max_x
                    AND source_node.y BETWEEN :min_y AND :max_y
                    AND target_node.x BETWEEN :min_x AND :max_x
                    AND target_node.y BETWEEN :min_y AND :max_y
                ORDER BY distance_sq ASC, e.lod_rank ASC
                LIMIT :limit
                """,
                    order_by=(
                        "selected.distance_sq, selected.edge_lod_rank, selected.relationship_id"
                    ),
                )
            ),
            {
                "projection_id": projection.id,
                "min_x": min_x,
                "min_y": min_y,
                "max_x": max_x,
                "max_y": max_y,
                "limit": max_edges + 1,
            },
        )
        .mappings()
        .all()
    )
    has_more_edges = len(rows) > max_edges
    rows = rows[:max_edges]

    node_by_id: dict[str, list[Any]] = {}
    relationship_type_counts: Counter[str] = Counter()
    edges: list[list[Any]] = []
    for index, row in enumerate(rows):
        source_id = str(row["from_entity_id"])
        target_id = str(row["to_entity_id"])
        if source_id not in node_by_id:
            node_by_id[source_id] = [
                source_id,
                source_id,
                "entity",
                1,
                0,
                row["source_degree"],
                row["source_pagerank"],
                row["source_betweenness"],
                row["source_node_community"],
                row["source_x"],
                row["source_y"],
                row["source_lod_rank"],
                1,
            ]
        if target_id not in node_by_id:
            node_by_id[target_id] = [
                target_id,
                target_id,
                "entity",
                1,
                0,
                row["target_degree"],
                row["target_pagerank"],
                row["target_betweenness"],
                row["target_node_community"],
                row["target_x"],
                row["target_y"],
                row["target_lod_rank"],
                1,
            ]
        relationship_type = row["relationship_type"]
        relationship_type_counts[relationship_type] += 1
        edges.append(
            [
                str(row["relationship_id"]),
                source_id,
                target_id,
                relationship_type,
                index,
                row["source_community"],
                row["target_community"],
                row["intra_community"],
                _epoch_or_none(row["valid_from"]),
                _epoch_or_none(row["valid_to"]),
            ]
        )

    return ProjectedGraphWindow(
        nodes=list(node_by_id.values()),
        edges=edges,
        type_counts={"entity": len(node_by_id)} if node_by_id else {},
        relationship_type_counts=dict(relationship_type_counts),
        mode="spatial",
        max_nodes=max_nodes,
        max_edges=max_edges,
        has_more_nodes=projection.node_count > len(node_by_id),
        has_more_edges=has_more_edges,
    )
