"""Space-aware reads for the three full-projection binary artifacts.

The relational selects already exist and are NOT restated here: the full and
overview builders keep reading ``windows/loader_queries.py``'s
``_full_projection_nodes_sql`` and the ids builder keeps reading
``binary/queries.py``'s ``_full_projection_node_ids_sql`` in the projection
space. Only one thing is genuinely new.

*Geographic node selects.* They read ``geo_x``/``geo_y`` instead of ``x``/``y``,
admit only placed nodes, and rank by ``geo_lod_rank``. That cannot be a flag on
the relational statement without producing one query whose plan nobody can
reason about, which is the same reason ``binary/queries.py`` keeps the
geographic window SQL separate from the ranked window SQL.

Full-projection EDGES are deliberately not restated here either, in either
space. Which supply links are model-inferred does not depend on the coordinate
space they are drawn in, so ``evidence_class`` is selected by the single
``windows/loader_queries.py::_full_projection_edges_sql`` that already serves
the JSON window.

The placement-reason breakdown lives here too because it is a read against the
same projection with the same branch overlay, and every builder needs it for
the ``geo_placement`` header block.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlmodel import Session

from backend.core.network.projections.binary.queries import (
    _OPEN_ENTITY_PREDICATE,
    open_entity_predicate,
)
from backend.core.network.projections.geo_placement import _PLACEMENT_COUNTS_SQL
from backend.core.network.projections.geo_sql import (
    PROJECTION_PLACEMENTS_OVERLAY,
    PROJECTION_TYPES_OVERLAY,
    bound_types_cte,
    visible_placements_cte,
)
from backend.core.network.projections.profile_labels import (
    projection_profile_label_join_sql,
)
from backend.core.network.projections.windows.space import (
    SPACE_LNGLAT,
    SPACE_PROJECTION,
    Space,
)
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection

# Bucket for a node whose type IS geo-bound but which carries no coordinate and
# no stated reason: either it was never placed at all (reclassified into a bound
# type, placement never run) or a placement row exists that the render model has
# not picked up yet. Both are "on the map's books but not on the map", which is
# exactly what the pane chrome has to be able to say out loud.
_UNPLACED_REASON = "unplaced"

_FULL_NODE_ENTITY_COLUMNS = """
            pn.degree,
            pn.pagerank,
            pn.betweenness,
            pn.community,
            COALESCE(NULLIF(ep.display_name, ''), e.canonical_name) AS canonical_name,
            e.entity_type,
            e.mention_count,
            COALESCE(cardinality(e.source_documents), 0) AS source_document_count,
            e.valid_from,
            e.valid_to
"""

_FULL_NODE_JOINS = f"""
        FROM network_graph_projection_nodes pn
        JOIN entities e ON e.id = pn.entity_id
{projection_profile_label_join_sql(open_only=True)}
"""


def _geo_full_projection_nodes_sql():
    """Every PLACED node, geographically ranked.

    No LIMIT: this is the full-projection artifact, and its node count is what
    ``matching.py`` compares against ``projection.geo_node_count``. An
    unplaced node has no honest position on a map, so it is absent rather than
    packed at a fallback coordinate.

    Ranked on the plain ``geo_lod_rank`` column. ``geo_placement`` is the only
    writer of the three ``geo_*`` columns and sets them in one UPDATE and
    nulls them in one UPDATE, so the old ``COALESCE(geo_lod_rank, lod_rank)``
    could never reach its second argument -- it only made
    ``ix_network_graph_projection_nodes_projection_geo_rank`` ineligible and
    forced a sort of every placed node in the projection.

    Keeps only open records, like the windowed geographic selects.
    This artifact is cached per projection and served to whoever asks next, so
    there is no point in it at which a per-viewer redaction could run, and in
    this space the packed payload IS the coordinate. The exclusion was missing
    here only because the route currently 422s a full/overview read in the
    geographic space -- the statement is written, space-parameterized and one
    caller away from serving every classified facility's position to every
    viewer, which is not a state to leave a query in.
    """

    return text(
        f"""
        SELECT
            pn.entity_id,
            pn.geo_x AS x,
            pn.geo_y AS y,
            pn.geo_z AS z,
            pn.geo_lod_rank AS lod_rank,
{_FULL_NODE_ENTITY_COLUMNS}
{_FULL_NODE_JOINS}
        WHERE pn.projection_id = :projection_id
          AND e.archived_at IS NULL
          AND pn.geo_x IS NOT NULL
          {_OPEN_ENTITY_PREDICATE}
        ORDER BY pn.geo_lod_rank ASC
        """
    ).bindparams(bindparam("projection_id", type_=PG_UUID(as_uuid=True)))


def _geo_full_projection_node_ids_sql():
    """Placed node ids and labels in the same order as the geographic selects.

    The id map is an index into the render arrays, so its order has to be the
    order the coordinates were packed in or every hover resolves to the wrong
    facility. That is why the ORDER BY here has to stay character-for-character
    the one ``_geo_full_projection_nodes_sql`` uses -- and why the open-record
    filter has to match it too. An id map built over a wider population than
    the coordinate arrays does not merely name a hidden facility, it shifts
    every id after it by one and mislabels the entire map.
    """

    return text(
        f"""
        SELECT
            pn.entity_id,
            COALESCE(NULLIF(ep.display_name, ''), e.canonical_name) AS canonical_name
        FROM network_graph_projection_nodes pn
        JOIN entities e ON e.id = pn.entity_id
{projection_profile_label_join_sql(open_only=True)}
        WHERE pn.projection_id = :projection_id
          AND e.archived_at IS NULL
          AND pn.geo_x IS NOT NULL
          {_OPEN_ENTITY_PREDICATE}
        ORDER BY pn.geo_lod_rank ASC
        """
    ).bindparams(bindparam("projection_id", type_=PG_UUID(as_uuid=True)))


# Why bound-but-unplaced nodes are counted from the TYPE registry and not from
# `entity_geo_positions`: an entity reclassified into a bound type may have no
# placement row of any status, and counting placement rows would report zero
# for exactly the case where a whole type is missing from the map. Same
# argument, and the same branch overlay, as `geo_placement.py`'s counts, which
# is why both CTEs come from `geo_sql` rather than being spelled again here.
#
# The overlay is the PROJECTION's branch, bound as `:project_branch_id`: this
# is a builder read on a worker whose ambient branch scope is whatever the
# drain last set, so the projection row is the only statement of which branch
# these counts belong to.
#
# `visible_placements` is deliberately NOT `placed_only` and NOT
# `bound_types_only` here. This query counts nodes with no `geo_x`, so the
# placement row it wants is the one that says WHY -- a `missing` or `unparsed`
# row, which `placed_only` would drop and leave bucketed as `unplaced`. The
# binding test is the outer join to `bound_types`, which is what makes the
# buckets sum to `geo_unplaceable_count`.
_GEO_REASON_COUNT_CTES = f"""{bound_types_cte(branch_predicate=PROJECTION_TYPES_OVERLAY)},{
    visible_placements_cte(
        columns=("placement_reason",),
        branch_predicate=PROJECTION_PLACEMENTS_OVERLAY,
    )
}"""

_GEO_PLACEMENT_REASON_COUNTS_SQL = f"""
    WITH {_GEO_REASON_COUNT_CTES}
    SELECT
        COALESCE(placement.placement_reason, :unplaced_reason) AS reason,
        count(*)::integer AS node_count
    FROM network_graph_projection_nodes node
    JOIN entities entity ON entity.id = node.entity_id
    JOIN bound_types bound_type
      ON bound_type.name = entity.entity_type
     AND bound_type.geo_binding <> '{{}}'::jsonb
    LEFT JOIN visible_placements placement ON placement.entity_id = node.entity_id
    WHERE node.projection_id = :projection_id
      AND node.geo_x IS NULL
      AND entity.archived_at IS NULL
      {open_entity_predicate("entity")}
    GROUP BY 1
"""


def _geo_placement_reason_counts_sql():
    return text(_GEO_PLACEMENT_REASON_COUNTS_SQL).bindparams(
        bindparam("projection_id", type_=PG_UUID(as_uuid=True)),
        bindparam("project_id", type_=PG_UUID(as_uuid=True)),
        bindparam("tenant_id", type_=PG_UUID(as_uuid=True)),
        bindparam("project_branch_id", type_=PG_UUID(as_uuid=True)),
    )


def geo_placement_reason_counts(
    session: Session,
    *,
    projection: NetworkGraphProjection,
) -> dict[str, int]:
    """Why each bound-but-unplaced node is missing from the map.

    The buckets sum to the shared header's ``unplaceable`` total: both use
    the same open/countable bound-type nodes without ``geo_x``. A header that
    reported a total nobody could break down would leave an operator with
    "1,204 facilities are missing" and no next step.
    """

    rows = session.execute(
        _geo_placement_reason_counts_sql(),
        {
            "projection_id": projection.id,
            "project_id": projection.project_id,
            "tenant_id": projection.tenant_id,
            "project_branch_id": projection.project_branch_id,
            "unplaced_reason": _UNPLACED_REASON,
        },
    ).all()
    return {str(row.reason): int(row.node_count) for row in rows}


def space_header_fields(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    space: Space,
) -> dict[str, Any]:
    """Coordinate identity and exact placement totals for the shared open population."""

    if space != SPACE_LNGLAT:
        return {"coordinate_space": SPACE_PROJECTION}
    placed, unplaceable = open_geo_placement_counts(session, projection)
    return {
        "coordinate_space": SPACE_LNGLAT,
        "geo_placement_signature": projection.geo_placement_signature,
        "geo_placement": {
            "placed": placed,
            "unplaceable": unplaceable,
            "by_reason": geo_placement_reason_counts(session, projection=projection),
        },
    }


def space_artifact_fields(
    projection: NetworkGraphProjection,
    *,
    space: Space,
) -> dict[str, Any]:
    """The subset of the header that the freshness predicates read back."""

    if space != SPACE_LNGLAT:
        return {"coordinate_space": SPACE_PROJECTION}
    return {
        "coordinate_space": SPACE_LNGLAT,
        "geo_placement_signature": projection.geo_placement_signature,
    }


def open_geo_placement_counts(
    session: Session, projection: NetworkGraphProjection
) -> tuple[int, int]:
    """Count exactly the placed and bound-but-unplaced shared binary members."""
    from backend.core.network.projections.gated_counts import project_has_record_access

    if not project_has_record_access(session, projection.project_id):
        return int(projection.geo_node_count or 0), int(projection.geo_unplaceable_count or 0)
    row = session.execute(
        text(_PLACEMENT_COUNTS_SQL + open_entity_predicate("entity")),
        {
            "projection_id": projection.id,
            "project_id": projection.project_id,
            "tenant_id": projection.tenant_id,
            "project_branch_id": projection.project_branch_id,
        },
    ).one()
    return int(row.placed_node_count or 0), int(row.unplaceable_node_count or 0)


def space_total_node_count(
    session: Session, projection: NetworkGraphProjection, space: Space
) -> int:
    """Count the same open population as the packed artifact in this coordinate space."""
    if space == SPACE_LNGLAT:
        return open_geo_placement_counts(session, projection)[0]
    from backend.core.network.projections.binary.exclusion import projection_artifact_exclusion

    return max(
        0,
        projection.node_count - projection_artifact_exclusion(session, projection=projection).count,
    )


__all__ = [
    "_geo_full_projection_node_ids_sql",
    "_geo_full_projection_nodes_sql",
    "geo_placement_reason_counts",
    "space_artifact_fields",
    "space_header_fields",
    "space_total_node_count",
]
