"""Bounded graph-window loading from persisted projection rows."""

from __future__ import annotations

import uuid
from collections import Counter
from typing import Any, Sequence

from sqlmodel import Session

from backend.core.network.projections.contracts import ProjectedGraphWindow
from backend.core.network.projections.viewer_analysis import with_viewer_window_metrics
from backend.core.network.projections.windows.loader_edges import (
    _edges_touching_with_context,
    _projected_edges_between,
)
from backend.core.network.projections.windows.loader_filters import _entity_property_clauses
from backend.core.network.projections.windows.loader_focus import _projected_focus_node_rows
from backend.core.network.projections.windows.loader_full import (
    _load_full_projected_graph_window,
)
from backend.core.network.projections.windows.loader_geo import (
    GEO_WINDOW_MODE,
    geo_incident_edges_with_context,
)
from backend.core.network.projections.windows.loader_lookups import (
    _display_name_lookup,
    _entity_lookup,
    _epoch_or_none,
    _relationship_edge_fields_lookup,
)
from backend.core.network.projections.windows.loader_tile_policy import (
    operation_hidden_records,
)
from backend.core.network.projections.windows.ranking import (
    projected_geo_node_page,
    projected_ranked_node_rows,
    projected_spatial_node_rows,
)
from backend.core.network.projections.windows.space import (
    GEO_LAT_MAX,
    GEO_LAT_MIN,
    GEO_LON_MAX,
    GEO_LON_MIN,
    SPACE_LNGLAT,
    SPACE_PROJECTION,
    Space,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection
from backend.modules.ontology.property_filters import PropertyFilter
from backend.modules.permissions.data_access.rules import AccessOperation


@with_viewer_window_metrics
def load_projected_graph_window(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    max_nodes: int,
    max_edges: int,
    entity_types: list[str] | None = None,
    relationship_types: list[str] | None = None,
    min_mention_count: int = 1,
    property_filters: Sequence[PropertyFilter] | None = None,
    center_entity_ids: list[uuid.UUID] | None = None,
    hops: int = 1,
    bbox: tuple[float, float, float, float] | None = None,
    compact: bool = False,
    space: Space = SPACE_PROJECTION,
    operation: AccessOperation = "read",
) -> ProjectedGraphWindow:
    """Load a bounded graph response window from persisted projection rows.

    ``space`` picks which coordinates the window is read through. In
    ``lnglat`` only placed nodes are eligible, ``bbox`` is a lon/lat box that
    may wrap the antimeridian, and edges are selected by incidence rather
    than by both endpoints -- a dependency leaving the viewport is the fact a
    map is being read for.

    Every select runs on the caller's governed session, so the window holds
    only records the caller may read. Records ``operation`` refuses (a public
    read also requires ``embed``) are dropped before any label, count or edge
    is produced.
    """

    centers = tuple(center_entity_ids or ())
    geographic = space == SPACE_LNGLAT
    if geographic and centers:
        # The route already answers this with a 422. Refusing here too keeps
        # the loader total: there is no geographic reading of "expand N hops
        # from this entity" that puts every returned node somewhere honest.
        raise ValueError("center_entity_ids have no meaning in the geographic space")
    entity_type_filter = {t for t in entity_types or [] if t}
    relationship_type_filter = {t for t in relationship_types or [] if t}
    property_clauses = _entity_property_clauses(
        session,
        projection=projection,
        property_filters=property_filters,
    )
    has_filters = (
        bool(entity_type_filter)
        or bool(relationship_type_filter)
        or bool(property_clauses)
        or min_mention_count > 1
    )

    if (
        not geographic
        and not has_filters
        and not centers
        and bbox is None
        and max_nodes >= projection.node_count
    ):
        # Never the geographic space: the full window selects every projected
        # node, and an unplaced node has no coordinate to render.
        return _load_full_projected_graph_window(
            session,
            projection=projection,
            max_nodes=max_nodes,
            max_edges=max_edges,
            compact=compact,
            operation=operation,
        )

    if geographic:
        # No focus branch here, and not an omission: a focus expansion is a
        # graph-distance question, the route refuses ``center_entity_id`` in
        # this space with a 422, and answering one on a map would return nodes
        # with nowhere honest to draw them.
        #
        # An absent bbox is the whole earth, not the whole projection: the
        # partial geo index still excludes unplaced nodes.
        geo_bbox = bbox or (GEO_LON_MIN, GEO_LAT_MIN, GEO_LON_MAX, GEO_LAT_MAX)
        # Selection and "is there more" come back together, from the population
        # this caller may read. Neither figure is derived from
        # ``projection.geo_node_count``: pairing that project-wide total with a
        # box-scoped count would make the flag a coordinate oracle. See
        # ``ranking.projected_geo_node_page``.
        node_rows, has_more_nodes = projected_geo_node_page(
            session,
            projection=projection,
            bbox=geo_bbox,
            max_nodes=max_nodes,
            entity_types=entity_type_filter,
            min_mention_count=min_mention_count,
            property_clauses=property_clauses,
        )
        center_missing = False
        window_hops = None
        mode = GEO_WINDOW_MODE
    elif centers:
        (
            node_rows,
            has_more_nodes,
            center_missing,
            window_hops,
        ) = _projected_focus_node_rows(
            session,
            projection=projection,
            center_entity_ids=centers,
            hops=hops,
            max_nodes=max_nodes,
            max_edges=max_edges,
            entity_types=entity_type_filter,
            relationship_types=relationship_type_filter,
            min_mention_count=min_mention_count,
            property_clauses=property_clauses,
        )
        mode = "focus"
    elif bbox is not None:
        # Viewport-streamed window: the most-important nodes inside the visible
        # bounding box. ``has_more_nodes`` stays whole-graph relative so the
        # client keeps streaming on pan/zoom while the graph exceeds the budget.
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
        center_missing = False
        window_hops = None
        mode = "spatial"
    else:
        node_rows = projected_ranked_node_rows(
            session,
            projection=projection,
            max_nodes=max_nodes,
            max_edges=max_edges,
            entity_types=entity_type_filter,
            relationship_types=relationship_type_filter,
            min_mention_count=min_mention_count,
            property_clauses=property_clauses,
        )
        has_more_nodes = projection.node_count > len(node_rows)
        center_missing = False
        window_hops = None
        mode = "ranked"

    if not node_rows:
        return ProjectedGraphWindow(
            nodes=[],
            edges=[],
            type_counts={},
            relationship_type_counts={},
            mode=mode,
            max_nodes=max_nodes,
            max_edges=max_edges,
            has_more_nodes=has_more_nodes,
            has_more_edges=False,
            center_entity_ids=centers,
            hops=window_hops,
            center_missing=center_missing,
        )

    entity_ids = [row.entity_id for row in node_rows]
    entity_lookup = _entity_lookup(session, entity_ids)
    node_rows = [row for row in node_rows if row.entity_id in entity_lookup]
    if not node_rows:
        return ProjectedGraphWindow(
            nodes=[],
            edges=[],
            type_counts={},
            relationship_type_counts={},
            mode=mode,
            max_nodes=max_nodes,
            max_edges=max_edges,
            has_more_nodes=has_more_nodes,
            has_more_edges=False,
            center_entity_ids=centers,
            hops=window_hops,
            center_missing=center_missing,
        )
    entity_ids = [row.entity_id for row in node_rows]
    # Only the profile display_name is needed for node labels here; select just
    # that column instead of loading full EntityProfile rows (heavy JSON: claim
    # groups, generated fields, source counts) for every node in the window.
    display_name_lookup = _display_name_lookup(session, entity_ids)

    # Property/type filters select a node SET, and an edge survives when
    # EITHER endpoint matched. Strict both-endpoints matching made a filter
    # on a property only one side carries (e.g. a person-only sport_code
    # against person->institution edges) return a node cloud with zero
    # edges, or nothing at all in ego mode where the centre itself was
    # filtered out. The counterpart nodes are pulled back in below so every
    # kept edge has somewhere to land.
    matched_entity_ids = set(entity_ids)
    # Entity-TYPE filters keep their strict semantics: asking for one type
    # means only that type. Property filters are the case that needed
    # loosening -- a property one side of an edge cannot carry should not
    # silently empty the graph.
    if geographic:
        # Incidence, not both-endpoints. See loader_geo: a supply link whose
        # far end is off-screen must render as a link leaving the viewport.
        rendered_rows, edge_rows, has_more_edges = geo_incident_edges_with_context(
            session,
            projection=projection,
            node_rows=node_rows,
            max_nodes=max_nodes,
            max_edges=max_edges,
            relationship_types=relationship_type_filter,
        )
        context_rows = [row for row in rendered_rows if row.entity_id not in matched_entity_ids]
        if context_rows:
            entity_lookup.update(_entity_lookup(session, [row.entity_id for row in context_rows]))
            display_name_lookup.update(
                _display_name_lookup(session, [row.entity_id for row in context_rows])
            )
            node_rows = [row for row in rendered_rows if row.entity_id in entity_lookup]
            entity_ids = [row.entity_id for row in node_rows]
        edge_rows = [
            row
            for row in edge_rows
            if row.from_entity_id in entity_lookup and row.to_entity_id in entity_lookup
        ]
    elif property_clauses:
        context_rows, edge_rows, has_more_edges = _edges_touching_with_context(
            session,
            projection=projection,
            matched_entity_ids=matched_entity_ids,
            max_edges=max_edges,
            relationship_types=relationship_type_filter,
        )
        if context_rows:
            node_rows = list(node_rows) + [
                row for row in context_rows if row.entity_id not in matched_entity_ids
            ]
            entity_ids = [row.entity_id for row in node_rows]
            entity_lookup.update(
                _entity_lookup(
                    session,
                    [row.entity_id for row in context_rows],
                )
            )
            node_rows = [row for row in node_rows if row.entity_id in entity_lookup]
            entity_ids = [row.entity_id for row in node_rows]
            display_name_lookup.update(
                _display_name_lookup(session, [row.entity_id for row in context_rows])
            )
        edge_rows = [
            row
            for row in edge_rows
            if row.from_entity_id in entity_lookup and row.to_entity_id in entity_lookup
        ]
    else:
        edge_rows, has_more_edges = _projected_edges_between(
            session,
            projection=projection,
            entity_ids=matched_entity_ids,
            max_edges=max_edges,
            relationship_types=relationship_type_filter,
        )
    hidden_entities, hidden_relationships = operation_hidden_records(
        session,
        projection,
        entity_ids=[row.entity_id for row in node_rows],
        relationship_ids=[row.relationship_id for row in edge_rows],
        operation=operation,
    )
    if hidden_entities or hidden_relationships:
        node_rows = [row for row in node_rows if row.entity_id not in hidden_entities]
        if len(node_rows) < max_nodes:
            has_more_nodes = False
        edge_rows = [
            row
            for row in edge_rows
            if row.relationship_id not in hidden_relationships
            and row.from_entity_id not in hidden_entities
            and row.to_entity_id not in hidden_entities
        ]
        has_more_edges = has_more_edges and len(edge_rows) >= max_edges
    edge_fields = _relationship_edge_fields_lookup(
        session,
        [row.relationship_id for row in edge_rows],
        project_id=projection.project_id,
        tenant_id=projection.tenant_id,
        project_branch_id=projection.project_branch_id,
    )

    nodes: list[Any] = []
    type_counts: Counter[str] = Counter()
    for node_row in node_rows:
        node_entity = entity_lookup.get(node_row.entity_id)
        if node_entity is None:
            continue
        display_name = display_name_lookup.get(node_row.entity_id)
        # The per-node ``properties`` dict is intentionally omitted from the
        # graph-window payload: it is the heaviest field (entity-dense
        # ontologies carry hundreds of bytes to KBs per node) and nothing in
        # the render path uses it -- the live pane fetches full detail on
        # demand via ``/network/entity/{id}``.
        type_counts[node_entity.entity_type] += 1
        # In the geographic space the node's position IS its longitude and
        # latitude, carried on x/y like every other window. There is no second
        # lon/lat pair: the window's ``meta`` already states the coordinate
        # space, and a duplicate field is one that can disagree with x/y.
        nodes.append(
            {
                "id": str(node_row.entity_id),
                "label": display_name or node_entity.canonical_name,
                "entity_type": node_entity.entity_type,
                "mention_count": node_entity.mention_count or 0,
                "source_document_count": len(node_entity.source_documents or []),
                "valid_from": _epoch_or_none(node_entity.valid_from),
                "valid_to": _epoch_or_none(node_entity.valid_to),
                "metrics": {
                    "degree": node_row.degree,
                    "pagerank": node_row.pagerank,
                    "betweenness": node_row.betweenness,
                    "community": node_row.community,
                },
                "x": node_row.geo_x if geographic else node_row.x,
                "y": node_row.geo_y if geographic else node_row.y,
                # No fallback to the relational rank. A geographic row reaches
                # here only through a select that requires ``geo_x IS NOT
                # NULL``, and ``geo_placement`` sets geo_x/geo_y/geo_lod_rank
                # in one UPDATE and clears all three in another.
                "lod_rank": node_row.geo_lod_rank if geographic else node_row.lod_rank,
            }
        )

    edges: list[Any] = []
    relationship_type_counts: Counter[str] = Counter()
    for edge_row in edge_rows:
        if edge_row.relationship_id not in edge_fields:
            continue
        # Lean render payload: the projection edge row already carries the
        # relationship_type and communities. Evidence/provenance read-model
        # fields belong to the on-click detail fetch, not the render window.
        relationship_type = edge_row.relationship_type
        relationship_type_counts[relationship_type] += 1
        bounds = edge_fields[edge_row.relationship_id][1:]
        edge = {
            "id": str(edge_row.relationship_id),
            "source": str(edge_row.from_entity_id),
            "target": str(edge_row.to_entity_id),
            "relationship_type": relationship_type,
            "lod_rank": len(edges),
            "source_community": edge_row.source_community,
            "target_community": edge_row.target_community,
            "intra_community": edge_row.intra_community,
            "valid_from": bounds[0],
            "valid_to": bounds[1],
        }
        edges.append(edge)

    return ProjectedGraphWindow(
        nodes=nodes,
        edges=edges,
        type_counts=dict(type_counts),
        relationship_type_counts=dict(relationship_type_counts),
        mode=mode,
        max_nodes=max_nodes,
        max_edges=max_edges,
        has_more_nodes=has_more_nodes,
        has_more_edges=has_more_edges,
        center_entity_ids=centers,
        hops=window_hops,
        center_missing=center_missing,
    )


def center_window_meta(center_entity_ids: Sequence[uuid.UUID]) -> dict[str, Any]:
    """Render the focus centers into window meta, both spellings.

    The plural key is canonical; the singular is kept for older clients
    that still read it. Every emitter goes through here so the legacy
    spelling can be dropped in exactly one place.
    """
    if not center_entity_ids:
        return {}
    return {
        "center_entity_ids": [str(c) for c in center_entity_ids],
        "center_entity_id": str(center_entity_ids[0]),
    }


def projection_window_meta(window: ProjectedGraphWindow) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "mode": window.mode,
        "max_nodes": window.max_nodes,
        "max_edges": window.max_edges,
        "has_more_nodes": window.has_more_nodes,
        "has_more_edges": window.has_more_edges,
    }
    payload.update(center_window_meta(window.center_entity_ids))
    if window.hops is not None:
        payload["hops"] = window.hops
    if window.center_missing:
        payload["center_missing"] = True
    return payload
