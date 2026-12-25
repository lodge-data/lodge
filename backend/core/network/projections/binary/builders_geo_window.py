"""Builder for the packed geographic window artifact.

A dedicated builder, not the relational window builder with a flag, because the
QUERY is a different shape: the relational window is a global top-N by
``lod_rank`` with no spatial predicate at all, which is why its route carries no
bounding box, while the geographic window is a viewport read whose identity IS
its bounding box and which selects nodes first, then edges by incidence.

Only the query is different. The rows are packed by the shared
``packing._pack_network_graph_rows`` -- including the float64 high/low
coordinate split it documents -- so the two window artifacts cannot drift into
two array orders.

RESTRICTED RECORDS ARE NOT IN THIS ARTIFACT AT ALL. A window artifact is keyed
by projection, budget, bbox and label flag -- never by the caller -- and it is
served to whoever asks next, so there is no point in this builder at which a
per-viewer filter could run. Here the payload IS the coordinate, so the node
and edge queries keep only open records (``queries.open_entity_predicate``).

An entitled reader therefore does not see restricted facilities on the packed
map either. A facility absent from a map is a correct answer for a reader who
may not know it exists, while a facility drawn at its real location is not.
The per-request JSON window in ``windows/loader_window`` reads under the
caller's row-level security and does return them to an entitled reader.
"""

from __future__ import annotations

import hashlib
import math
import uuid
from dataclasses import dataclass
from typing import Any, Sequence

from sqlalchemy import BigInteger, Column, MetaData, Table, insert, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import Session, col, select

from backend.core.network.projections.binary.build_control import checkpoint
from backend.core.network.projections.binary.color_property import color_property_for_rows
from backend.core.network.projections.binary.constants import NETWORK_GRAPH_BINARY_FORMAT
from backend.core.network.projections.binary.keys import _window_artifact_key
from backend.core.network.projections.binary.packing import _pack_network_graph_rows
from backend.core.network.projections.binary.queries import (
    _geo_projection_context_nodes_sql,
    _geo_projection_incident_edges_sql,
    _geo_projection_window_node_count_sql,
    _geo_projection_window_nodes_sql,
    _geo_related_entity_ids_sql,
)
from backend.core.network.projections.binary.read_authority import prepare_binary_read
from backend.core.network.projections.binary.space_queries import space_artifact_fields
from backend.core.network.projections.binary.window_filters import GeoWindowFilters
from backend.core.network.projections.windows.space import (
    GEO_LAT_MAX,
    GEO_LAT_MIN,
    GEO_LON_MAX,
    GEO_LON_MIN,
    SPACE_LNGLAT,
    geo_bbox_token,
    geo_bbox_wraps,
    quantize_geo_bbox,
)
from backend.models.knowledge.entities import Entity
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionNode,
)
from backend.modules.ontology.property_filters import (
    build_property_filter_clause,
    parse_property_filters,
)
from backend.modules.ontology.property_values.service import (
    property_definitions_for_project,
)

# Out-of-viewport counterparts hydrated per unit of in-viewport node budget.
# Matches the JSON geographic tile loader: enough that a well-connected region
# keeps its outbound links, bounded so a continental viewport cannot become a
# full node scan.
_GEO_CONTEXT_NODE_BUDGET_RATIO = 1.0

# How much wider the snapped cache box can be than the viewport it serves, per
# axis squared. A cell is at most a quarter of the span (the power-of-two floor
# puts a span in 8..16 cells, so one cell per edge is <= 2/8), which bounds the
# area at 1.5625x. The node budget is scaled by this so the viewport keeps its
# full share after the client culls the extra.
GEO_SNAPPED_BUDGET_FACTOR = 1.5625

_WORLD_BBOX = (GEO_LON_MIN, GEO_LAT_MIN, GEO_LON_MAX, GEO_LAT_MAX)


def build_network_graph_binary_geo_window(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    max_nodes: int,
    max_edges: int,
    include_labels: bool = False,
    bbox: tuple[float, float, float, float] | None = None,
    color_property: str | None = None,
    filters: GeoWindowFilters | None = None,
) -> tuple[bytes, dict[str, Any]]:
    """Pack the placed nodes in a lon/lat box plus the edges incident to them.

    A named ``color_property`` is encoded over the RENDERED nodes -- the in-view
    ones and the out-of-viewport counterparts hydrated for their edges -- because
    those are the nodes this artifact draws. Encoding only the in-view set would
    leave every context node reading as "no value" and put a false grey dot at
    the far end of each outbound link.
    """

    prepare_binary_read(session, projection)
    quantized = quantize_geo_bbox(bbox) if bbox is not None else _WORLD_BBOX
    wrapped = geo_bbox_wraps(quantized)
    # The node-side filters are populated into a PostgreSQL temp relation once,
    # through the same clause builder the entity list uses. The relation keeps
    # an exact, potentially projection-sized result server-side.
    filter_relation = _geo_filtered_entity_ids(session, projection=projection, filters=filters)
    relationship_filtered = bool(filters and filters.relationship_types)
    bbox_params = {
        "projection_id": projection.id,
        "min_x": quantized[0],
        "min_y": quantized[1],
        "max_x": quantized[2],
        "max_y": quantized[3],
    }

    # Selected over the SNAPPED box, which is up to one cell per edge wider
    # than the viewport, so the budget is widened to match. ``geo_lod_rank`` is
    # a global importance order rather than a distance from the camera, so a
    # plain ``LIMIT max_nodes`` over the wider box lets out-of-viewport nodes
    # outrank in-viewport ones and silently drop entities the operator is
    # looking at -- the exact failure the pane's placement summary exists to
    # make impossible. Scaling by the worst-case widening keeps the viewport's
    # own share intact after the client culls to its bounds, and the factor is
    # a constant so it does not fragment the cache key.
    node_budget = math.ceil(max_nodes * GEO_SNAPPED_BUDGET_FACTOR)
    node_rows = list(
        session.execute(
            _geo_projection_window_nodes_sql(
                wrapped=wrapped,
                filter_relation=filter_relation.name if filter_relation else None,
            ),
            {**bbox_params, "max_nodes": node_budget},
        ).all()
    )
    checkpoint("nodes_loaded", 0, len(node_rows))
    in_bbox_placed_count = int(
        session.execute(
            _geo_projection_window_node_count_sql(
                wrapped=wrapped,
                filter_relation=filter_relation.name if filter_relation else None,
            ),
            bbox_params,
        ).scalar_one()
    )
    checkpoint("viewport_counted", len(node_rows), len(node_rows))

    edge_rows: list[Any] = []
    context_rows: list[Any] = []
    if node_rows:
        in_view_ids = {row.entity_id for row in node_rows}
        edge_params: dict[str, Any] = {
            "projection_id": projection.id,
            "selected_node_ids": [row.entity_id for row in node_rows],
            "max_edges": max_edges + 1,
        }
        if relationship_filtered:
            edge_params["filter_relationship_types"] = list(
                filters.relationship_types if filters else ()
            )
        edge_rows = list(
            session.execute(
                _geo_projection_incident_edges_sql(relationship_filtered=relationship_filtered),
                edge_params,
            ).all()
        )
        checkpoint("edges_loaded", 0, len(edge_rows))
        context_rows = _context_node_rows(
            session,
            projection=projection,
            edge_rows=edge_rows,
            in_view_ids=in_view_ids,
            budget=max(1, int(max_nodes * _GEO_CONTEXT_NODE_BUDGET_RATIO)),
            filter_relation=filter_relation,
        )
        checkpoint("context_loaded", len(context_rows), len(context_rows))

    rendered_rows = node_rows + context_rows
    rendered_ids = {row.entity_id for row in rendered_rows}
    # An edge whose counterpart did not survive the context budget, or has no
    # placement at all, is dropped rather than drawn to nowhere.
    kept_edges = [
        row
        for row in edge_rows
        if row.from_entity_id in rendered_ids and row.to_entity_id in rendered_ids
    ]
    has_more_edges = len(edge_rows) > max_edges or len(kept_edges) < len(edge_rows)
    limited_edges = kept_edges[:max_edges]

    data = _pack_network_graph_rows(
        session,
        projection=projection,
        node_rows=rendered_rows,
        edge_rows=limited_edges,
        include_labels=include_labels,
        color_property=color_property_for_rows(
            session,
            projection=projection,
            key=color_property,
            node_rows=rendered_rows,
        ),
        space=SPACE_LNGLAT,
        bbox=quantized,
        in_bbox_placed_count=in_bbox_placed_count,
        graph_window={
            "mode": "geographic",
            "max_nodes": max_nodes,
            "max_edges": max_edges,
            # Both sides of this comparison are the SNAPPED box: the count and
            # the rows come from the same query pair, so the flag stays
            # self-consistent, which is what ``_assert_window_flag_is_box_scoped``
            # checks. It is a statement about the artifact's box, not about the
            # caller's viewport, and the client culls before it draws.
            "has_more_nodes": in_bbox_placed_count > len(node_rows),
            "has_more_edges": has_more_edges,
            "in_view_node_count": len(node_rows),
            "context_node_count": len(context_rows),
        },
    )
    sha256 = hashlib.sha256(data).hexdigest()
    return data, {
        "format": NETWORK_GRAPH_BINARY_FORMAT,
        "blob_key": _window_artifact_key(
            projection,
            sha256,
            max_nodes=max_nodes,
            max_edges=max_edges,
            include_labels=include_labels,
            space=SPACE_LNGLAT,
            bbox=bbox,
            color_property=color_property,
            filters=filters,
        ),
        "byte_size": len(data),
        "sha256": sha256,
        "projection_id": str(projection.id),
        "node_count": len(rendered_rows),
        "edge_count": len(limited_edges),
        "include_labels": include_labels,
        "node_id_encoding": "array" if include_labels else "uuid16",
        "graph_signature": projection.graph_signature,
        "layout_algorithm": projection.layout_algorithm,
        "max_nodes": max_nodes,
        "max_edges": max_edges,
        # Only when a property was named; see ``builders_full`` for why the
        # uncoloured entry must stay byte-for-byte what it was.
        **({"color_property_key": color_property} if color_property is not None else {}),
        **({"filters_token": filters.cache_token()} if filters else {}),
        "bbox_token": geo_bbox_token(bbox),
        "in_bbox_placed_count": in_bbox_placed_count,
        **space_artifact_fields(projection, space=SPACE_LNGLAT),
    }


def _context_node_rows(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    edge_rows: Sequence[Any],
    in_view_ids: set[uuid.UUID],
    budget: int,
    filter_relation: "_GeoFilterRelation | None" = None,
) -> list[Any]:
    """Placed positions for out-of-viewport endpoints, admitted by edge rank.

    Edge rows arrive in ``lod_rank`` order, and SQL applies node membership
    before the context budget, so rejected endpoints cannot consume slots.
    """

    candidate_relation = _temp_relation(session, name=f"binary_geo_filter_{uuid.uuid4().hex[:24]}")
    batch: list[dict[str, Any]] = []
    ordinal = 0
    for row in edge_rows:
        for endpoint in (row.from_entity_id, row.to_entity_id):
            if endpoint in in_view_ids:
                continue
            batch.append({"entity_id": endpoint, "ordinal": ordinal})
            ordinal += 1
            if len(batch) >= 1024:
                session.execute(
                    pg_insert(candidate_relation).on_conflict_do_nothing(
                        index_elements=["entity_id"]
                    ),
                    batch,
                )
                batch.clear()
    if batch:
        session.execute(
            pg_insert(candidate_relation).on_conflict_do_nothing(index_elements=["entity_id"]),
            batch,
        )
    return list(
        session.execute(
            _geo_projection_context_nodes_sql(
                candidate_relation=candidate_relation.name,
                filter_relation=filter_relation.name if filter_relation else None,
            ),
            {
                "projection_id": projection.id,
                "context_budget": budget,
            },
        ).all()
    )


@dataclass(frozen=True)
class _GeoFilterRelation:
    """A session-local relation containing the exact matching entity IDs."""

    name: str


_TEMP_RELATION_METADATA = MetaData()


def _temp_relation(session: Session, *, name: str) -> Table:
    """Create an isolated, indexed temp relation without transferring rows."""

    prefix = "binary_geo_filter_"
    suffix = name.removeprefix(prefix)
    if (
        not name.startswith(prefix)
        or len(suffix) != 24
        or any(character not in "0123456789abcdef" for character in suffix)
    ):
        raise ValueError("unexpected geographic filter relation")
    session.execute(
        text(
            # Dropped with the transaction: this now also runs on pooled API
            # connections, where a relation per filter combination would
            # otherwise live as long as the connection does.
            f"CREATE TEMP TABLE IF NOT EXISTS pg_temp.{name} "
            "(entity_id uuid PRIMARY KEY, ordinal bigint) ON COMMIT DROP"
        )
    )
    session.execute(text(f"TRUNCATE TABLE pg_temp.{name}"))
    return Table(
        name,
        _TEMP_RELATION_METADATA,
        Column("entity_id", PG_UUID(as_uuid=True), primary_key=True),
        Column("ordinal", BigInteger),
        schema="pg_temp",
        extend_existing=True,
    )


def _geo_filtered_entity_ids(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    filters: GeoWindowFilters | None,
) -> _GeoFilterRelation | None:
    """Materialize node-side filters into a server-side temp relation.

    ``None`` means "no node filter"; the SQL then stays byte-identical to the
    unfiltered form. Resolution reuses ``parse_property_filters`` +
    ``build_property_filter_clause`` -- the exact machinery behind the entity
    list and the JSON graph -- so the packed window cannot drift from them.

    The result can be projection-sized, so it must never cross the Python
    boundary as a list or set. The relation is session-local and keyed by the
    projection/filter identity; PostgreSQL performs the full INSERT ... SELECT
    and subsequent node queries probe its primary key.
    """

    if filters is None or not filters.filters_nodes:
        return None

    relation_key = hashlib.sha256(
        f"{projection.id}:{filters.cache_token()}".encode("utf-8")
    ).hexdigest()[:24]
    relation_name = f"binary_geo_filter_{relation_key}"
    related_relation: _GeoFilterRelation | None = None
    if filters.center_entity_ids:
        related_relation = _related_entity_ids(
            session,
            projection=projection,
            center_entity_ids=[uuid.UUID(c) for c in filters.center_entity_ids],
            hops=filters.hops,
        )
        if not (filters.entity_types or filters.prop):
            return related_relation

    relation = _temp_relation(session, name=relation_name)

    query = (
        select(col(NetworkGraphProjectionNode.entity_id))
        .join(Entity, col(Entity.id) == col(NetworkGraphProjectionNode.entity_id))
        .where(
            col(NetworkGraphProjectionNode.projection_id) == projection.id,
            col(NetworkGraphProjectionNode.geo_x).is_not(None),
            col(Entity.archived_at).is_(None),
        )
    )
    if filters.entity_types:
        query = query.where(col(Entity.entity_type).in_(filters.entity_types))
    if filters.prop:
        # Grammar was validated at the route; re-parsing here is one pass over
        # a handful of short strings and keeps this callable from raw tuples.
        parsed = parse_property_filters(list(filters.prop))
        definitions_by_name = property_definitions_for_project(
            session,
            tenant_id=projection.tenant_id,
            project_id=projection.project_id,
        )
        for clause in build_property_filter_clause(
            parsed,
            target="entity",
            project_id=projection.project_id,
            tenant_id=projection.tenant_id,
            definitions_by_name=definitions_by_name,
        ):
            query = query.where(clause)
    query = query.distinct()
    if related_relation is not None:
        related_table = Table(
            related_relation.name,
            _TEMP_RELATION_METADATA,
            Column("entity_id", PG_UUID(as_uuid=True), primary_key=True),
            Column("ordinal", BigInteger),
            schema="pg_temp",
            extend_existing=True,
        )
        query = query.join(
            related_table,
            related_table.c.entity_id == col(NetworkGraphProjectionNode.entity_id),
        )
    session.execute(insert(relation).from_select(["entity_id"], query))
    return _GeoFilterRelation(relation_name)


def _related_entity_ids(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    center_entity_ids: list[uuid.UUID],
    hops: int,
) -> _GeoFilterRelation:
    """Resolve the centers' unioned projection-edge neighbourhood; see the
    SQL's docstring in ``queries`` for why it reads projection edges and
    refuses to route through restricted records."""

    relation_key = hashlib.sha256(
        (
            f"{projection.id}:{','.join(sorted(str(item) for item in center_entity_ids))}:{hops}"
        ).encode("utf-8")
    ).hexdigest()[:24]
    relation_name = f"binary_geo_filter_{relation_key}"
    relation = _temp_relation(session, name=relation_name)
    session.execute(
        insert(relation).from_select(
            ["entity_id"],
            _geo_related_entity_ids_sql()
            .columns(entity_id=PG_UUID(as_uuid=True))
            .bindparams(
                centers=center_entity_ids,
                hops=hops,
                projection_id=projection.id,
            ),
        )
    )
    return _GeoFilterRelation(relation_name)


__all__ = ["build_network_graph_binary_geo_window"]
