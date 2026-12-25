"""SQL text builders for packed binary render artifacts.

The geographic statements at the bottom are a separate set rather than a
parameterization of the relational ones. They select on different columns,
rank on a different column, carry a bounding box the relational window has no
concept of, and pick edges by incidence rather than by containment. Folding
all of that into the relational SQL with conditionals would have produced one
statement that is hard to read and impossible to reason about a query plan
for.
"""

from __future__ import annotations

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

from backend.core.network.projections.profile_labels import (
    projection_profile_label_join_sql,
)
from backend.core.network.projections.windows.ranking import GEO_IN_BBOX_COUNT_CAP
from backend.core.ontology.logical_relationships import (
    with_selected_relationship_bounds_sql,
)

# Node columns shared by the relational and geographic selects, minus the
# coordinate pair and the rank, which are what differ between the spaces.
_NODE_ENTITY_COLUMNS = """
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

_NODE_JOINS = f"""
        FROM network_graph_projection_nodes pn
        JOIN entities e ON e.id = pn.entity_id
{projection_profile_label_join_sql(open_only=True)}
"""


def _ranked_projection_nodes_sql():
    return text(
        f"""
        SELECT
            pn.entity_id,
            pn.x,
            pn.y,
            pn.lod_rank,
{_NODE_ENTITY_COLUMNS}
{_NODE_JOINS}
        WHERE pn.projection_id = :projection_id
          AND e.archived_at IS NULL
          {_OPEN_ENTITY_PREDICATE}
        ORDER BY pn.lod_rank ASC
        LIMIT :max_nodes
        """
    ).bindparams(bindparam("projection_id", type_=PG_UUID(as_uuid=True)))


def _full_projection_node_ids_sql():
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
          {_OPEN_ENTITY_PREDICATE}
        ORDER BY pn.lod_rank ASC
        """
    ).bindparams(bindparam("projection_id", type_=PG_UUID(as_uuid=True)))


def _ranked_projection_window_edges_sql():
    return text(
        with_selected_relationship_bounds_sql(
            f"""
        WITH selected_nodes AS (
            SELECT unnest(CAST(:selected_node_ids AS uuid[])) AS entity_id
        )
        SELECT
            edge.relationship_id,
            edge.from_entity_id,
            edge.to_entity_id,
            edge.relationship_type,
            edge.lod_rank,
            edge.source_community,
            edge.target_community,
            edge.intra_community,
            edge.evidence_class
        FROM network_graph_projection_edges edge
        JOIN selected_nodes source_node ON source_node.entity_id = edge.from_entity_id
        JOIN selected_nodes target_node ON target_node.entity_id = edge.to_entity_id
        WHERE edge.projection_id = :projection_id{_OPEN_EDGE_PREDICATE}
        ORDER BY edge.lod_rank ASC
        LIMIT :max_edges
        """
        )
    ).bindparams(
        bindparam("projection_id", type_=PG_UUID(as_uuid=True)),
        bindparam("selected_node_ids", type_=ARRAY(PG_UUID(as_uuid=True))),
    )


# Shared bytes exclude read, aggregate and embed restrictions even for entitled
# callers. The SQL receiver returns only that universally open projection set.
def open_entity_predicate(entity_alias: str = "e") -> str:
    """Require a known projection entity to belong to the shared open population.

    A node of another project is never shared: whether a reader may see it depends
    on that project's access, which the projection's own project does not decide.
    """
    return f"""
          AND {entity_alias}.access_tuple_id IS NULL
          AND {entity_alias}.project_id = (
              SELECT project_id FROM network_graph_projections WHERE id=:projection_id)
          AND (NOT (SELECT lodge_project_has_graph_restrictions(project_id)
                    FROM network_graph_projections WHERE id=:projection_id)
               OR {entity_alias}.id IN (
                    SELECT lodge_network_binary_open_members(:projection_id, 'entity')))"""


def open_relationship_predicate(edge_alias: str) -> str:
    """Require an open logical relationship and two open/countable endpoints.

    ``edge_alias`` names a ``network_graph_projection_edges`` row. An edge that
    reaches another project is never shared, for the reason nodes of another
    project are not.
    """
    relationship_id_expr = f"{edge_alias}.relationship_id"
    return f"""
          AND {edge_alias}.from_entity_project_id IS NULL
          AND {edge_alias}.to_entity_project_id IS NULL
          AND (NOT (SELECT lodge_project_has_graph_restrictions(project_id)
                    FROM network_graph_projections WHERE id=:projection_id)
               OR {relationship_id_expr} IN (
                    SELECT lodge_network_binary_open_members(:projection_id, 'relationship')))"""


def open_property_value_predicate(value_alias: str) -> str:
    """Require the selected typed value itself, including its field operations, to be open."""
    return f"""
          AND (NOT (SELECT lodge_project_has_graph_restrictions(project_id)
                    FROM network_graph_projections WHERE id=:projection_id)
               OR {value_alias}.id IN (
                   SELECT lodge_network_binary_open_property_values(
                       :projection_id,:property_name)))"""


_OPEN_ENTITY_PREDICATE = open_entity_predicate()
# Every edge statement here aliases the edge table ``edge``.
_OPEN_EDGE_PREDICATE = open_relationship_predicate("edge")


def node_render_order(prefix: str = "") -> str:
    """The ONE ordering every relational node read and node index must use.

    A packed node's array slot is ``row_number() OVER (ORDER BY <this>)``, and
    anything positional that accompanies those arrays -- the label stream the
    public embed writes into its header, the id map, the edge endpoint indexes
    -- has to walk the same order or it attaches each value to its neighbour.

    ``lod_rank`` alone does not settle it. It is
    ``hash(entity_id) % 32768 + (65535 - degree) * 32768``, so two nodes tie
    whenever they share a degree AND a hash bucket, which in a large graph's
    low-degree tail is common rather than exotic. It also carries no unique
    constraint. The ``entity_id`` tiebreak is what makes the order total.

    This lives in one function because the agreement is otherwise only a
    convention spelled out in four separate SQL strings, and a convention is
    exactly what drifted here before: the public label read ordered by rank
    alone while the node index it had to match ordered by rank and id.

    ``prefix`` qualifies the columns (``"pn."`` inside a join, empty over a
    subquery alias).
    """

    return f"{prefix}lod_rank ASC, {prefix}entity_id ASC"


def _geo_bbox_predicate(*, wrapped: bool) -> str:
    """Bounding-box predicate over the geographic columns.

    A viewport crossing the antimeridian arrives as ``min_x > max_x``, and the
    reading is ONE disjunction over the same index, not two queries whose
    results are merged afterwards. A second code path for the wrapped case is
    a second thing that can drift.
    """

    longitude = (
        "AND (pn.geo_x >= :min_x OR pn.geo_x <= :max_x)"
        if wrapped
        else "AND pn.geo_x >= :min_x\n          AND pn.geo_x <= :max_x"
    )
    return f"""
          AND pn.geo_x IS NOT NULL
          AND pn.geo_y >= :min_y
          AND pn.geo_y <= :max_y
          {longitude}
    """


# Temp relation membership keeps graph-sized UUID arrays out of request binds.


def _validate_geo_relation(relation: str) -> None:
    prefix = "binary_geo_filter_"
    suffix = relation.removeprefix(prefix)
    if (
        not relation.startswith(prefix)
        or len(suffix) != 24
        or any(character not in "0123456789abcdef" for character in suffix)
    ):
        raise ValueError("unexpected geographic filter relation")


def _geo_filtered_relation_predicate(relation: str) -> str:
    """Build an EXISTS probe against a builder-owned temp relation."""

    _validate_geo_relation(relation)
    return f"""
          AND EXISTS (
                SELECT 1
                FROM pg_temp.{relation} filter_entity
                WHERE filter_entity.entity_id = pn.entity_id
          )"""


def _geo_filter_predicate(*, relation: str | None) -> str:
    return _geo_filtered_relation_predicate(relation) if relation is not None else ""


def _geo_projection_window_nodes_sql(*, wrapped: bool, filter_relation: str | None = None):
    """Placed nodes inside a lon/lat box, geographically ranked, budget-capped.

    This is the node-first half of the geographic window: the box selects, the
    rank prioritizes, the budget truncates. Edges come afterwards, from the
    node set, not the other way around.

    ``geo_lod_rank`` is read and ordered by DIRECTLY, with no
    ``COALESCE(geo_lod_rank, lod_rank)`` fallback. The fallback was dead:
    ``geo_placement`` is the only writer of these three columns, and it sets
    all three in one UPDATE (``_APPLY_PLACEMENT_SQL``, where the rank is a
    ``row_number()`` and so never null) and nulls all three in one UPDATE
    (``_CLEAR_UNPLACED_SQL``), so ``geo_x IS NOT NULL`` implies
    ``geo_lod_rank IS NOT NULL``. And it was expensive: ordering by an
    expression makes
    ``ix_network_graph_projection_nodes_projection_geo_rank`` -- keyed exactly
    ``(projection_id, geo_lod_rank) WHERE geo_x IS NOT NULL`` -- ineligible, so
    every row the box holds had to be materialized and sorted. The trailing
    ``, pn.lod_rank`` tiebreaker went with it: ``geo_lod_rank`` is a
    ``row_number()`` over the projection, so it is already unique and the
    second key only served to break the index ordering.
    """

    return text(
        f"""
        SELECT
            pn.entity_id,
            pn.geo_x AS x,
            pn.geo_y AS y,
            pn.geo_z AS z,
            pn.geo_lod_rank AS lod_rank,
{_NODE_ENTITY_COLUMNS}
{_NODE_JOINS}
        WHERE pn.projection_id = :projection_id
          AND e.archived_at IS NULL
          {_OPEN_ENTITY_PREDICATE}{_geo_filter_predicate(relation=filter_relation)}
{_geo_bbox_predicate(wrapped=wrapped)}
        ORDER BY pn.geo_lod_rank ASC
        LIMIT :max_nodes
        """
    ).bindparams(bindparam("projection_id", type_=PG_UUID(as_uuid=True)))


def _geo_projection_window_node_count_sql(*, wrapped: bool, filter_relation: str | None = None):
    """How many placed nodes the box holds, ignoring the node budget.

    Feeds the pane's "showing N of M in view" readout. Without it a truncated
    window is indistinguishable from a complete one, which is the difference
    between a map and a biased sample presented as a map.

    CAPPED at ``GEO_IN_BBOX_COUNT_CAP``, and the readout is why: it exists to
    tell an analyst that the window is a sample, and "5,000 of 200,000+" says
    that as well as an exact figure does. Uncapped this counted every placed
    node in the box on EVERY tile request, so a continental viewport on a
    million-facility project paid a full index scan of the box per pan and per
    zoom to compute a number nobody reads past the first two digits. The inner
    ``LIMIT`` stops the scan at the cap instead.

    The cap is a SQL literal rather than a bind parameter on purpose: callers
    pass only the bbox parameter dict, and a new required bind would be a
    silent ``KeyError`` at the call site rather than a compile error here.

    A returned value ABOVE the cap means "at least the cap"; that is the
    signal a consumer renders the trailing ``+`` from.
    """

    return text(
        f"""
        SELECT count(*)
        FROM (
            SELECT 1
            FROM network_graph_projection_nodes pn
            JOIN entities e ON e.id = pn.entity_id
            WHERE pn.projection_id = :projection_id
              AND e.archived_at IS NULL
              {_OPEN_ENTITY_PREDICATE}{_geo_filter_predicate(relation=filter_relation)}
{_geo_bbox_predicate(wrapped=wrapped)}
            LIMIT {GEO_IN_BBOX_COUNT_CAP + 1}
        ) capped
        """
    ).bindparams(bindparam("projection_id", type_=PG_UUID(as_uuid=True)))


def _geo_projection_incident_edges_sql(*, relationship_filtered: bool = False):
    """Edges with AT LEAST ONE endpoint in the selected node set.

    The relational window requires both endpoints, which on a map deletes
    exactly the links worth looking at: zoom into a town whose every supply
    line leaves the region and a both-endpoints select returns nothing.

    Written as two index-driven scans unioned rather than one OR, so each half
    is served by ``ix_network_graph_projection_edges_projection_from_lod`` and
    ``..._to_lod`` respectively; an OR across the two columns cannot use
    either. The inner LIMITs bound the scans, and the outer ORDER BY re-ranks
    the merged set by importance.
    """

    rel_predicate = (
        "\n                  AND edge.relationship_type"
        " = ANY(CAST(:filter_relationship_types AS text[]))"
        if relationship_filtered
        else ""
    )
    return text(
        with_selected_relationship_bounds_sql(
            f"""
        WITH selected_nodes AS (
            SELECT unnest(CAST(:selected_node_ids AS uuid[])) AS entity_id
        ),
        incident AS (
            (
                SELECT edge.id
                FROM network_graph_projection_edges edge
                JOIN selected_nodes sn ON sn.entity_id = edge.from_entity_id
                WHERE edge.projection_id = :projection_id{rel_predicate}{_OPEN_EDGE_PREDICATE}
                ORDER BY edge.lod_rank ASC
                LIMIT :max_edges
            )
            UNION
            (
                SELECT edge.id
                FROM network_graph_projection_edges edge
                JOIN selected_nodes sn ON sn.entity_id = edge.to_entity_id
                WHERE edge.projection_id = :projection_id{rel_predicate}{_OPEN_EDGE_PREDICATE}
                ORDER BY edge.lod_rank ASC
                LIMIT :max_edges
            )
        )
        SELECT
            edge.relationship_id,
            edge.from_entity_id,
            edge.to_entity_id,
            edge.relationship_type,
            edge.lod_rank,
            edge.source_community,
            edge.target_community,
            edge.intra_community,
            edge.evidence_class
        FROM network_graph_projection_edges edge
        JOIN incident ON incident.id = edge.id
        ORDER BY edge.lod_rank ASC
        LIMIT :max_edges
        """
        )
    ).bindparams(
        bindparam("projection_id", type_=PG_UUID(as_uuid=True)),
        bindparam("selected_node_ids", type_=ARRAY(PG_UUID(as_uuid=True))),
    )


def _geo_related_entity_ids_sql():
    """Entities within :hops projection-edge hops of ANY :centers, centers
    included. Multiple centers seed one frontier, so the result is the
    union of their neighbourhoods for the cost of a single traversal.

    Traverses the canonical, review-gated and scoped projection edge set,
    so neighbourhood expansion sees exactly the population the window packs.

    Each recursive leg is a directed index probe (projection_id, from/to)
    and hops are bounded by the route, so the worst case is hops passes
    over the projection's edge set.

    Restricted entities and relationships neither seed nor conduct the
    expansion: a frontier that expanded THROUGH a restricted intermediate would
    shift the packed set and its counts whenever that record's relationships
    changed, which tells a reader something about a record they may not see.
    The final node queries also exclude them, but exclusion at pack time hides
    the record, not its influence on the set.
    """

    return text(
        f"""
        WITH RECURSIVE frontier(entity_id, depth) AS (
            SELECT e.id, 0
            FROM entities e
            WHERE e.id = ANY(CAST(:centers AS uuid[]))
              AND e.archived_at IS NULL
              {open_entity_predicate("e")}
              -- Seeds must belong to this projection. Raw text() SQL gets
              -- no ambient tenant/branch scoping, so without this a
              -- foreign uuid would be accepted as a seed; membership makes
              -- the query safe standing alone instead of relying on the
              -- pack-time intersection two layers up.
              AND EXISTS (
                  SELECT 1 FROM network_graph_projection_nodes pn
                  WHERE pn.projection_id = :projection_id
                    AND pn.entity_id = e.id
              )
            UNION
            -- Postgres allows ONE reference to the recursive term, so the
            -- two directions live in the edge subquery instead; each half
            -- still probes its own (projection_id, endpoint) index.
            SELECT directed.other_id, f.depth + 1
            FROM frontier f
            JOIN (
                SELECT edge.from_entity_id AS this_id, edge.to_entity_id AS other_id
                FROM network_graph_projection_edges edge
                WHERE edge.projection_id = :projection_id{_OPEN_EDGE_PREDICATE}
                UNION ALL
                SELECT edge.to_entity_id, edge.from_entity_id
                FROM network_graph_projection_edges edge
                WHERE edge.projection_id = :projection_id{_OPEN_EDGE_PREDICATE}
            ) directed ON directed.this_id = f.entity_id
            JOIN entities e ON e.id = directed.other_id
            WHERE f.depth < :hops
              AND e.archived_at IS NULL
              {open_entity_predicate("e")}
        )
        SELECT DISTINCT entity_id FROM frontier
        """
    ).bindparams(
        bindparam("projection_id", type_=PG_UUID(as_uuid=True)),
        bindparam("centers", type_=ARRAY(PG_UUID(as_uuid=True))),
    )


def _geo_projection_context_nodes_sql(
    *, candidate_relation: str, filter_relation: str | None = None
):
    """Placed positions for eligible out-of-viewport edge endpoints."""

    _validate_geo_relation(candidate_relation)
    return text(
        f"""
        SELECT
            pn.entity_id,
            pn.geo_x AS x,
            pn.geo_y AS y,
            pn.geo_z AS z,
            pn.geo_lod_rank AS lod_rank,
{_NODE_ENTITY_COLUMNS}
{_NODE_JOINS}
        JOIN pg_temp.{candidate_relation} requested
          ON requested.entity_id = pn.entity_id
        WHERE pn.projection_id = :projection_id
          AND pn.geo_x IS NOT NULL
          AND e.archived_at IS NULL
          {_OPEN_ENTITY_PREDICATE}{_geo_filter_predicate(relation=filter_relation)}
        ORDER BY requested.ordinal
        LIMIT :context_budget
        """
    ).bindparams(
        bindparam("projection_id", type_=PG_UUID(as_uuid=True)),
    )
