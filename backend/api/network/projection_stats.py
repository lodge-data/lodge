"""Projection-backed network statistics for API routes.

Every count here is taken over the same population, or the response leaks by
subtraction: the gap between a total and per-type figures computed over a
different population says how many records are hidden and of which types. Each
figure is computed on the caller's governed session, where row-level security
leaves out the records the caller cannot read, and without the visible records
whose requirements refuse ``aggregate`` (``gated_projection_counts``).
Relationships incident to a refused entity are left out with it.
"""

from __future__ import annotations

from typing import Any, Literal, cast

from sqlalchemy import text
from sqlmodel import Session

from backend.core.network.projections.gated_counts import (
    GatedProjectionCounts,
    gated_projection_counts,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection


def projected_network_stats_response(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    graph_projection_meta: dict[str, Any] | None = None,
    community_offset: int = 0,
    community_limit: int = 100,
    type_offset: int = 0,
    relationship_type_offset: int = 0,
    type_limit: int = 100,
) -> dict[str, Any]:
    """Return graph statistics from persisted projection rows.

    This intentionally avoids hydrating the project graph into NetworkX. Some
    historical fields, such as clustering and connected components, are not
    materialized by the projection pipeline, so they are returned as neutral
    values with a status marker instead of being recomputed live.
    """

    counts = gated_projection_counts(session, projection)
    node_count = counts.entities
    edge_count = counts.relationships
    density = 0.0
    if node_count > 1:
        density = round(edge_count / (node_count * (node_count - 1)), 6)

    entity_types = projected_network_type_page(
        session,
        projection=projection,
        kind="entity",
        counts=counts,
        offset=type_offset,
        limit=type_limit,
    )
    relationship_types = projected_network_type_page(
        session,
        projection=projection,
        kind="relationship",
        counts=counts,
        offset=relationship_type_offset,
        limit=type_limit,
    )
    return {
        "node_count": node_count,
        "edge_count": edge_count,
        "density": density,
        "avg_degree": round(2 * edge_count / node_count, 2) if node_count else 0.0,
        "avg_clustering": 0.0,
        "components": 0,
        "largest_component_size": 0,
        "communities": _community_sizes(
            session, projection, counts, offset=community_offset, limit=community_limit
        ),
        "communities_page": {
            "offset": community_offset,
            "limit": community_limit,
            "total": counts.communities,
            "has_more": community_offset + community_limit < counts.communities,
            "complete": community_offset == 0 and counts.communities <= community_limit,
            "next_offset": (
                community_offset + community_limit
                if community_offset + community_limit < counts.communities
                else None
            ),
        },
        "type_counts": entity_types["items"],
        "relationship_type_counts": relationship_types["items"],
        "type_counts_page": entity_types["page"],
        "relationship_type_counts_page": relationship_types["page"],
        "graph_projection": _stats_graph_projection_meta(
            projection,
            graph_projection_meta=graph_projection_meta,
        ),
        "stats_source": "network_graph_projection",
        "component_stats_status": "not_materialized",
    }


def projected_network_type_counts(session: Session, *, projection: NetworkGraphProjection):
    """First exact global facet pages, with explicit pagination metadata."""
    counts = gated_projection_counts(session, projection)
    return (
        projected_network_type_page(session, projection=projection, kind="entity", counts=counts),
        projected_network_type_page(
            session, projection=projection, kind="relationship", counts=counts
        ),
    )


def _stats_graph_projection_meta(
    projection: NetworkGraphProjection,
    *,
    graph_projection_meta: dict[str, Any] | None,
) -> dict[str, Any]:
    if graph_projection_meta is not None:
        return dict(graph_projection_meta)
    # Mirrors ``projections.store.projection_meta`` and, like it, carries no
    # counts: this block sits in the same response as the gated totals, and the
    # projection row's raw figures differenced against them say how much is
    # hidden.
    return {
        "id": str(projection.id),
        "status": "fresh",
        "signature": projection.graph_signature,
        "layout_algorithm": projection.layout_algorithm,
        "updated_at": projection.updated_at.isoformat(),
    }


def projected_network_type_page(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    kind: str,
    offset: int = 0,
    limit: int = 100,
    counts: GatedProjectionCounts | None = None,
) -> dict[str, Any]:
    """An exact bounded page of global caller-admitted type counts."""
    if kind not in {"entity", "relationship"} or offset < 0 or not 1 <= limit <= 1000:
        raise ValueError("Invalid network type page")
    counts = counts or gated_projection_counts(session, projection)
    if counts.analysis_request_id is not None:
        from backend.core.network.projections.viewer_analysis_authority import read_analysis_types

        result = read_analysis_types(
            session,
            counts.analysis_request_id,
            kind=cast(Literal["entity", "relationship"], kind),
            offset=offset,
            limit=limit,
        )
        if result is None:
            from fastapi import HTTPException

            raise HTTPException(
                status_code=409, detail="Network analysis changed; refresh this view"
            )
        items, total = result["items"], result["total"]
    else:
        source = (
            "SELECT entity.entity_type AS name,count(*)::bigint AS value "
            "FROM network_graph_projection_nodes node "
            "JOIN entities entity ON entity.id=node.entity_id "
            "WHERE node.projection_id=:projection_id AND entity.project_id=:project_id "
            "AND entity.tenant_id IS NOT DISTINCT FROM :tenant_id "
            "AND NOT(node.entity_id=ANY(CAST(:denied_entities AS uuid[]))) "
            "GROUP BY entity.entity_type"
            if kind == "entity"
            else "SELECT edge.relationship_type AS name,count(*)::bigint AS value "
            "FROM network_graph_projection_edges edge WHERE edge.projection_id=:projection_id "
            "AND NOT(edge.relationship_id=ANY(CAST(:denied_edges AS uuid[]))) "
            "AND NOT(edge.from_entity_id=ANY(CAST(:denied_entities AS uuid[]))) "
            "AND NOT(edge.to_entity_id=ANY(CAST(:denied_entities AS uuid[]))) "
            "GROUP BY edge.relationship_type"
        )
        row = session.execute(
            text(
                "WITH groups AS MATERIALIZED (" + source + ") "
                "SELECT coalesce(jsonb_object_agg(page.name,page.value),'{}'::jsonb) AS items, "
                "(SELECT count(*) FROM groups) AS total FROM (SELECT * FROM groups "
                "ORDER BY name LIMIT :limit OFFSET :offset) page"
            ),
            {
                "projection_id": projection.id,
                "project_id": projection.project_id,
                "tenant_id": projection.tenant_id,
                "denied_entities": sorted(counts.denied_entity_ids),
                "denied_edges": sorted(counts.denied_relationship_ids),
                "limit": limit,
                "offset": offset,
            },
        ).one()
        items, total = row._mapping["items"], int(row.total)
    return {
        "items": items,
        "page": {
            "offset": offset,
            "limit": limit,
            "total": total,
            "has_more": offset + limit < total,
            "complete": offset == 0 and len(items) == total,
            "next_offset": offset + limit if offset + limit < total else None,
        },
    }


def _community_sizes(
    session: Session,
    projection: NetworkGraphProjection,
    counts: GatedProjectionCounts,
    *,
    offset: int = 0,
    limit: int = 100,
) -> list[dict[str, int]]:
    """Community sizes over the countable population.

    A community's size counts its members, so a size taken over another
    population counts hidden entities wherever one belongs to it.
    """
    if counts.analysis_request_id is not None:
        from backend.core.network.projections.viewer_analysis_authority import (
            read_analysis_communities,
        )

        page = read_analysis_communities(
            session, counts.analysis_request_id, offset=offset, limit=limit
        )
        if page is None:
            from fastapi import HTTPException

            raise HTTPException(
                status_code=409, detail="Network analysis changed; refresh this view"
            )
        return page["items"]
    if counts.community_sizes is not None:
        return [
            {"id": group, "size": size}
            for group, size in counts.community_sizes[offset : offset + limit]
        ]
    rows = session.execute(
        text(
            """
            SELECT community, count(*)::bigint
            FROM network_graph_projection_nodes
            WHERE projection_id = :projection_id
              AND NOT (entity_id = ANY(CAST(:denied_ids AS uuid[])))
            GROUP BY community
            ORDER BY count(*) DESC, community ASC LIMIT :limit OFFSET :offset
            """
        ),
        {
            "projection_id": projection.id,
            "denied_ids": sorted(counts.denied_entity_ids),
            "offset": offset,
            "limit": limit,
        },
    ).all()
    return [
        {"id": int(row[0] or 0), "size": int(row[1] or 0)} for row in rows if int(row[1] or 0) > 0
    ]


__all__ = ["projected_network_stats_response", "projected_network_type_page"]
