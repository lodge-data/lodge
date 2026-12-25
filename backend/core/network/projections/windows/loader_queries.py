"""Full-projection SQL text builders shared by window loaders and binary artifacts."""

from __future__ import annotations

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID

from backend.core.network.projections.profile_labels import (
    projection_profile_label_join_sql,
)
from backend.core.ontology.logical_relationships import (
    with_selected_relationship_bounds_sql,
)


def _full_projection_nodes_sql(*, extra_predicate: str = ""):
    """Every projection node, ranked.

    ``extra_predicate`` lets the packed-artifact builders append the
    caller-independent gate exclusion (binary/queries.py) without forking
    this statement; the per-caller JSON path passes nothing and keeps
    seeing every node, redacting per request.
    """
    return text(
        f"""
        SELECT
            pn.entity_id,
            pn.x,
            pn.y,
            pn.degree,
            pn.pagerank,
            pn.betweenness,
            pn.community,
            pn.lod_rank,
            COALESCE(NULLIF(ep.display_name, ''), e.canonical_name) AS canonical_name,
            e.entity_type,
            e.mention_count,
            COALESCE(cardinality(e.source_documents), 0) AS source_document_count,
            e.valid_from,
            e.valid_to
        FROM network_graph_projection_nodes pn
        JOIN entities e ON e.id = pn.entity_id
{projection_profile_label_join_sql()}
        WHERE pn.projection_id = :projection_id
          AND e.archived_at IS NULL
          {extra_predicate}
        ORDER BY pn.lod_rank ASC
        """
    ).bindparams(bindparam("projection_id", type_=PG_UUID(as_uuid=True)))


def _full_projection_edges_sql():
    """Every projection edge, ranked, with the fields every consumer needs.

    ``evidence_class`` is selected here rather than in a second near-identical
    statement for the binary builders. It is space-invariant -- whether a
    supply link is model-inferred or source-backed does not depend on which
    coordinates it is drawn in -- so a copy of this statement plus one column
    is a copy that can only drift.
    """

    return text(
        with_selected_relationship_bounds_sql(
            """
        SELECT
            pe.relationship_id,
            pe.from_entity_id,
            pe.to_entity_id,
            pe.relationship_type,
            pe.lod_rank,
            pe.source_community,
            pe.target_community,
            pe.intra_community,
            -- Read off the projection edge, NOT recomputed here: it is
            -- classified once in the projection stage builder against
            -- ``entity_relationships.properties``, which is the only point
            -- where those properties are still in scope, so the materializer
            -- and migration 0406 share one row source.
            pe.evidence_class
        FROM network_graph_projection_edges pe
        WHERE pe.projection_id = :projection_id
        ORDER BY pe.lod_rank ASC
        LIMIT :max_edges
        """
        )
    ).bindparams(bindparam("projection_id", type_=PG_UUID(as_uuid=True)))
