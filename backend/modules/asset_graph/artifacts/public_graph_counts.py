"""Header totals for a public graph artifact, over the records it packs."""

from __future__ import annotations

from sqlalchemy import text

from backend.core.network.projections.binary.queries import (
    open_entity_predicate,
    open_relationship_predicate,
)
from backend.core.network.projections.gated_counts import GatedProjectionCounts
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection

_PACKED_NODES = f"""
    SELECT node.entity_id, node.community
      FROM network_graph_projection_nodes node
      JOIN entities entity_row ON entity_row.id = node.entity_id
     WHERE node.projection_id = :projection_id
       AND entity_row.archived_at IS NULL{open_entity_predicate("entity_row")}
"""

_COUNTS_SQL = text(
    f"""
    WITH packed_nodes AS ({_PACKED_NODES})
    SELECT
        (SELECT count(*) FROM packed_nodes) AS entities,
        (SELECT count(DISTINCT community) FROM packed_nodes) AS communities,
        (SELECT count(*)
           FROM network_graph_projection_edges edge
           JOIN packed_nodes source_node ON source_node.entity_id = edge.from_entity_id
           JOIN packed_nodes target_node ON target_node.entity_id = edge.to_entity_id
          WHERE edge.projection_id = :projection_id
            {open_relationship_predicate("edge")}) AS relationships
    """
)


def public_graph_counts(session, projection: NetworkGraphProjection) -> GatedProjectionCounts:
    """The totals of the open, unarchived records a public artifact packs."""

    row = session.execute(_COUNTS_SQL, {"projection_id": projection.id}).one()
    return GatedProjectionCounts(
        entities=int(row.entities or 0),
        relationships=int(row.relationships or 0),
        communities=int(row.communities or 0),
        denied_entity_ids=frozenset(),
        denied_relationship_ids=frozenset(),
    )


__all__ = ["public_graph_counts"]
