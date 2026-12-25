"""Node-first viewport loading for the geographic coordinate space.

This is a DEDICATED path, not a parameterization of the relational tile
loader, because the relational tile loader is edge-driven and geography
breaks that assumption in both directions.

``_load_unfiltered_projected_edge_tile`` selects edges whose BOTH endpoints
sit inside the bbox and derives its node set from the returned edges. On a
force layout that is fine: the layout puts connected things near each other,
so a viewport is a neighbourhood. On a map it is wrong twice over. Zoom into
a town whose every supply link leaves the region and the pane renders
nothing, because no edge has both endpoints in view. And where edges do
survive, ``ORDER BY distance_sq`` spends the budget on the shortest links,
which are exactly the co-located ones nobody asked about, while the long-haul
dependency that IS the question sorts last.

So the geographic window is node-first:

1. Select placed nodes inside the lon/lat box, ranked geographically, capped
   by the node budget. This is the read the partial geo index exists for.
2. Fetch edges INCIDENT to that set -- one endpoint inside is enough --
   ordered by ``lod_rank``, which is importance, not length.
3. Hydrate the far endpoints so a link leaving the viewport renders as a link
   leaving the viewport instead of disappearing.

Step 3 is bounded. A continental viewport would otherwise pull the entire
node table in as "context", so far endpoints are admitted in edge-importance
order up to an explicit budget and any edge whose counterpart did not fit is
dropped rather than rendered dangling. An unplaced counterpart is dropped for
the same reason: there is no honest place to draw it on a map.
"""

from __future__ import annotations

import uuid
from collections import Counter
from typing import Any, Sequence

from sqlmodel import Session, col, select

from backend.core.network.projections.contracts import ProjectedGraphWindow
from backend.core.network.projections.viewer_analysis import with_viewer_window_metrics
from backend.core.network.projections.windows.loader_edges import _projected_adjacent_edges
from backend.core.network.projections.windows.loader_filters import _entity_property_clauses
from backend.core.network.projections.windows.loader_lookups import (
    _relationship_valid_bounds_lookup,
)
from backend.core.network.projections.windows.loader_tile_policy import (
    filter_public_compact_window,
)
from backend.core.network.projections.windows.ranking import projected_geo_node_page
from backend.models.knowledge.entities import Entity
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionNode,
)
from backend.modules.ontology.property_filters import PropertyFilter

# Out-of-viewport counterpart nodes hydrated so incident edges have somewhere
# to land, as a multiple of the in-viewport node budget. One extra budget's
# worth: enough that a well-connected region keeps its outbound links, bounded
# enough that a continental viewport cannot turn into a full node scan.
_GEO_CONTEXT_NODE_BUDGET_RATIO = 1.0

# The geographic window mode, distinct from the relational "spatial" tile so a
# response can be told apart in logs and in the pane's own meta.
GEO_WINDOW_MODE = "geographic"


@with_viewer_window_metrics
def load_geo_projected_graph_tile(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    bbox: tuple[float, float, float, float],
    max_nodes: int,
    max_edges: int,
    entity_types: list[str] | None = None,
    relationship_types: list[str] | None = None,
    min_mention_count: int = 1,
    property_filters: Sequence[PropertyFilter] | None = None,
) -> ProjectedGraphWindow:
    """Load a render-only geographic viewport tile from projection rows.

    ``bbox`` is ``(min_lon, min_lat, max_lon, max_lat)``. A box that crosses
    the antimeridian arrives with ``min_lon > max_lon`` and is read as one
    wrapped predicate; see ``ranking._spatial_bbox_clauses``.

    The in-view set is the caller's visible population, selected on the
    governed session: a tile is a positional array, so every row and every
    flag in it has to describe one population. A public read also drops
    embed-refused nodes (in view or context) and their edges.
    """

    entity_type_filter = {t for t in entity_types or [] if t}
    relationship_type_filter = {t for t in relationship_types or [] if t}
    property_clauses = _entity_property_clauses(
        session,
        projection=projection,
        property_filters=property_filters,
    )

    # Box-scoped, both halves from one population. A project-wide placed total
    # beside a box-scoped count would say "this box misses a placed node,
    # counting the ones you may not see", which bisects to a hidden
    # facility's coordinate.
    node_rows, has_more_nodes = projected_geo_node_page(
        session,
        projection=projection,
        bbox=bbox,
        max_nodes=max_nodes,
        entity_types=entity_type_filter,
        min_mention_count=min_mention_count,
        property_clauses=property_clauses,
    )
    if not node_rows:
        return ProjectedGraphWindow(
            nodes=[],
            edges=[],
            type_counts={},
            relationship_type_counts={},
            mode=GEO_WINDOW_MODE,
            max_nodes=max_nodes,
            max_edges=max_edges,
            has_more_nodes=has_more_nodes,
            has_more_edges=False,
        )

    in_view_ids = {row.entity_id for row in node_rows}
    rendered_rows, kept_edges, has_more_edges = geo_incident_edges_with_context(
        session,
        projection=projection,
        node_rows=node_rows,
        max_nodes=max_nodes,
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
            row.geo_x,
            row.geo_y,
            # The geographic rank, with no fallback to the relational one:
            # every row here comes from a select that requires a placement, and
            # ``geo_placement`` writes geo_x/geo_y/geo_lod_rank together and
            # clears them together. Falling back would mix force-layout
            # ordering into a geographic one.
            row.geo_lod_rank,
            1 if row.entity_id in in_view_ids else 0,
        ]
        for row in rendered_rows
    ]

    relationship_type_counts: Counter[str] = Counter()
    edges: list[list[Any]] = []
    valid_bounds = _relationship_valid_bounds_lookup(
        session, [row.relationship_id for row in kept_edges], projection_id=projection.id
    )
    for index, row in enumerate(kept_edges):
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
            mode=GEO_WINDOW_MODE,
            max_nodes=max_nodes,
            max_edges=max_edges,
            has_more_nodes=has_more_nodes,
            has_more_edges=has_more_edges,
        ),
    )


def geo_incident_edges_with_context(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    node_rows: Sequence[NetworkGraphProjectionNode],
    max_nodes: int,
    max_edges: int,
    relationship_types: set[str] | None = None,
) -> tuple[list[NetworkGraphProjectionNode], list[Any], bool]:
    """Edges incident to the in-view node set, plus the nodes they land on.

    One endpoint inside the viewport is enough. ``_projected_edges_between``
    requires both and is therefore never used for geography: the link leaving
    the region is the whole point of a supply map. Returns the full node set
    to render (in-view first, then bounded out-of-view counterparts), the
    edges that have both ends in that set, and whether edges were dropped.
    """

    in_view_ids = {row.entity_id for row in node_rows}
    edge_rows, has_more_edges = _projected_adjacent_edges(
        session,
        projection=projection,
        frontier_ids=in_view_ids,
        limit=max_edges,
        relationship_types=relationship_types,
    )
    context_rows = _geo_context_node_rows(
        session,
        projection=projection,
        edge_rows=edge_rows,
        in_view_ids=in_view_ids,
        budget=_geo_context_node_budget(max_nodes),
    )
    rendered_rows = list(node_rows) + context_rows
    rendered_ids = {row.entity_id for row in rendered_rows}
    kept_edges = [
        row
        for row in edge_rows
        if row.from_entity_id in rendered_ids and row.to_entity_id in rendered_ids
    ]
    return rendered_rows, kept_edges, has_more_edges or len(kept_edges) < len(edge_rows)


def _geo_context_node_budget(max_nodes: int) -> int:
    return max(1, int(max_nodes * _GEO_CONTEXT_NODE_BUDGET_RATIO))


def _geo_context_node_rows(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    edge_rows: Sequence[Any],
    in_view_ids: set[uuid.UUID],
    budget: int,
) -> list[NetworkGraphProjectionNode]:
    """Placed nodes outside the viewport that incident edges land on.

    Admitted in edge order, which is ``lod_rank`` order, so when the budget
    binds it is the least important links that lose their counterpart -- and
    those links are then dropped by the caller, never drawn to nowhere.
    Unplaced counterparts are excluded by the query: a node with no
    coordinate has no honest position on a map, and (0, 0) is not one.

    The edges come from the caller's governed session, and a relationship to
    an entity the caller may not read is itself unreadable, so every wanted
    counterpart is visible. An embed-refused counterpart on a public read is
    removed one level up, after ``has_more_edges`` is fixed, so it leaves with
    its edge and the flag can only understate.
    """

    wanted: list[uuid.UUID] = []
    seen: set[uuid.UUID] = set()
    for row in edge_rows:
        for endpoint in (row.from_entity_id, row.to_entity_id):
            if endpoint in in_view_ids or endpoint in seen:
                continue
            seen.add(endpoint)
            wanted.append(endpoint)
            if len(wanted) >= budget:
                break
        if len(wanted) >= budget:
            break
    if not wanted:
        return []
    rows = session.exec(
        select(NetworkGraphProjectionNode)
        .join(Entity, col(Entity.id) == col(NetworkGraphProjectionNode.entity_id))
        .where(col(NetworkGraphProjectionNode.projection_id) == projection.id)
        .where(col(NetworkGraphProjectionNode.entity_id).in_(tuple(wanted)))
        .where(col(NetworkGraphProjectionNode.geo_x).is_not(None))
        .where(col(Entity.archived_at).is_(None))
    ).all()
    return list(rows)


__all__ = [
    "GEO_WINDOW_MODE",
    "geo_incident_edges_with_context",
    "load_geo_projected_graph_tile",
]
