"""Typed SQL statements used by the disk-backed full graph writer."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from time import perf_counter
from typing import Any

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.engine import Result
from sqlmodel import Session

from backend.core.network.projections.binary.queries import (
    node_render_order,
    open_entity_predicate,
    open_relationship_predicate,
)
from backend.core.network.projections.profile_labels import (
    projection_profile_label_join_sql,
)
from backend.core.ontology.logical_relationships import (
    SELECTED_EDGE_BOUNDS_RELATION,
)
from backend.modules.asset_graph.runtime.deadline import record_graph_fetch_wait


def _node_read_sql(*, labels: bool = False) -> str:
    columns = (
        "pn.entity_id, COALESCE(NULLIF(ep.display_name, ''), e.canonical_name) AS canonical_name"
        if labels
        else "pn.entity_id, pn.x, pn.y, pn.degree, pn.pagerank, pn.betweenness, "
        "pn.community, pn.lod_rank, e.entity_type, e.mention_count, "
        "COALESCE(cardinality(e.source_documents), 0) AS source_document_count, "
        "e.valid_from, e.valid_to"
    )
    profile_join = projection_profile_label_join_sql(open_only=True) if labels else ""
    return f"""
    SELECT {columns}
    FROM network_graph_projection_nodes pn
    JOIN entities e ON e.id = pn.entity_id
    {profile_join}
    WHERE pn.projection_id = :projection_id AND e.archived_at IS NULL{open_entity_predicate("e")}
    ORDER BY {node_render_order("pn.")}
    """


_NODES_SQL_SOURCE = _node_read_sql()
_LABEL_NODES_SQL_SOURCE = _node_read_sql(labels=True)
_NODES_SQL = text(_NODES_SQL_SOURCE).bindparams(
    bindparam("projection_id", type_=PG_UUID(as_uuid=True))
)
# Full exports consume the entire projection. A selected-ID array is useful
# for a small window but forces a multi-million-ID GIN overlap probe here.
_EDGES_SELECTION_SOURCE = f"""
    SELECT pe.relationship_id, pe.from_entity_id, pe.to_entity_id,
           source_node.node_index AS source_index,
           target_node.node_index AS target_index,
           pe.relationship_type, pe.lod_rank, pe.source_community,
           pe.target_community, pe.intra_community, pe.evidence_class
    FROM network_graph_projection_edges pe
    JOIN pg_temp.lodge_binary_nodes source_node ON source_node.entity_id = pe.from_entity_id
    JOIN pg_temp.lodge_binary_nodes target_node ON target_node.entity_id = pe.to_entity_id
    WHERE pe.projection_id = :projection_id{open_relationship_predicate("pe")}
"""
# The overview artifact selects the densest ``:max_edges`` edges for first
# paint. It ranks every projection node to number them, so it is staged rather
# than joined into the read: on a graph of several million edges the
# selection and the hull together can overrun the per-statement cap under load
# and leave the pane spinning on a failed artifact.
_OVERVIEW_EDGES_SELECTION_SOURCE = f"""
    WITH ranked_nodes AS (
        SELECT pn.entity_id,
               row_number() OVER (ORDER BY {node_render_order("pn.")}) - 1 AS node_index
        FROM network_graph_projection_nodes pn
        JOIN entities e ON e.id = pn.entity_id
        WHERE pn.projection_id = :projection_id
          AND e.archived_at IS NULL{open_entity_predicate("e")}
    )
    SELECT pe.relationship_id, pe.from_entity_id, pe.to_entity_id,
           source_node.node_index AS source_index,
           target_node.node_index AS target_index,
           pe.relationship_type, pe.lod_rank, pe.evidence_class
      FROM network_graph_projection_edges pe
      JOIN ranked_nodes source_node ON source_node.entity_id = pe.from_entity_id
      JOIN ranked_nodes target_node ON target_node.entity_id = pe.to_entity_id
     WHERE pe.projection_id = :projection_id{open_relationship_predicate("pe")}
     ORDER BY pe.lod_rank, pe.relationship_id
     LIMIT :max_edges
    """


# The hull aggregate unnests every bundled observation in the project, so
# folding it into this read makes one statement both aggregate millions of
# observations and sort the whole selection. Staged separately (see
# ``full_read_stages``) each half stays well inside the per-statement cap,
# which one statement over several million edges does not.
_EDGES_SQL_SOURCE = f"""
    SELECT selected.*, rel.valid_from, rel.valid_to
    FROM pg_temp.network_selected_edges selected
    LEFT JOIN pg_temp.{SELECTED_EDGE_BOUNDS_RELATION} rel
      ON rel.id=selected.relationship_id
    ORDER BY selected.lod_rank, selected.relationship_id
"""
_EDGES_SQL = text(_EDGES_SQL_SOURCE)
_VISIBLE_COMMUNITY_COUNT_SQL = text(
    f"""
    SELECT count(DISTINCT pn.community)
      FROM network_graph_projection_nodes pn
      JOIN entities e ON e.id = pn.entity_id
     WHERE pn.projection_id = :projection_id
       AND e.archived_at IS NULL{open_entity_predicate("e")}
    """
)


_FULL_READ_PLAN_SQL = text("SET LOCAL cursor_tuple_fraction = 1.0")


def stream_full_read(
    session: Session,
    statement: Any,
    parameters: Mapping[str, Any],
    *,
    chunk: int,
) -> Result[Any]:
    """Open a server-side cursor over a read that consumes every row.

    A cursor is planned for its first rows (``cursor_tuple_fraction`` 0.1),
    which favours nested loops that start fast and finish never. An artifact
    read drains its whole result, so on a large graph the cursor plan is
    many times slower than one planned for the whole result. The
    setting is transaction-local, so it lasts exactly one build; every full projection stream
    opens through here so the next one cannot forget it.
    """
    session.execute(_FULL_READ_PLAN_SQL)
    started = perf_counter()
    try:
        return session.execute(
            statement.execution_options(stream_results=True, max_row_buffer=chunk),
            dict(parameters),
        )
    finally:
        # SQLAlchemy primes its row buffer after cursor execution, before
        # returning the result. The execute hook cannot see that first fetch.
        record_graph_fetch_wait(perf_counter() - started, includes_execute=True)


def visible_community_count(session: Session, projection_id: uuid.UUID) -> int:
    result = session.execute(
        _VISIBLE_COMMUNITY_COUNT_SQL,
        {"projection_id": projection_id},
    )
    return int(result.scalar_one() or 0)


__all__ = [
    "stream_full_read",
    "_EDGES_SQL",
    "_EDGES_SQL_SOURCE",
    "_OVERVIEW_EDGES_SELECTION_SOURCE",
    "_NODES_SQL",
    "_NODES_SQL_SOURCE",
    "_LABEL_NODES_SQL_SOURCE",
    "visible_community_count",
]
