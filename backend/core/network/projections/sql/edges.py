"""Edge insertion and cleanup SQL for set-based network projections."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import Any, cast

from sqlalchemy import Boolean, bindparam, text
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.engine import CursorResult
from sqlmodel import Session

_AFFECTED_EDGE_PREDICATE = (
    "AND (NOT :affected_only OR EXISTS (SELECT 1 FROM "
    "network_graph_projection_affected_entities affected "
    "WHERE affected.entity_id IN (edge.from_entity_id, edge.to_entity_id)))"
)
# Two statements on purpose: ``NOT EXISTS (...) OR EXISTS (...)`` under one
# WHERE forces PostgreSQL into per-row SubPlans, while each condition alone
# plans as a hashed anti-join or semi-join against the staged relations.
_DELETE_ABSENT_EDGES_SQL = text(
    "DELETE FROM network_graph_projection_edges edge "
    "WHERE edge.projection_id = :projection_id "
    f"{_AFFECTED_EDGE_PREDICATE} "
    "AND NOT EXISTS (SELECT 1 FROM network_graph_projection_relationships_stage stage "
    "WHERE stage.relationship_id = edge.relationship_id "
    "AND stage.from_entity_id = edge.from_entity_id "
    "AND stage.to_entity_id = edge.to_entity_id "
    "AND stage.relationship_type = edge.relationship_type "
    "AND stage.evidence_class = edge.evidence_class)"
).bindparams(
    bindparam("projection_id", type_=PG_UUID(as_uuid=True)),
    bindparam("affected_only", type_=Boolean()),
)
# The node stage is this projection's node rows, so joining it is the same
# membership test as the projection-scoped node self-join it replaces.
_DELETE_RECOMMUNITIZED_EDGES_SQL = text(
    "DELETE FROM network_graph_projection_edges edge "
    "USING network_graph_projection_nodes_stage source, "
    "network_graph_projection_nodes_stage target "
    "WHERE edge.projection_id = :projection_id "
    f"{_AFFECTED_EDGE_PREDICATE} "
    "AND source.entity_id = edge.from_entity_id "
    "AND target.entity_id = edge.to_entity_id "
    "AND (edge.source_community IS DISTINCT FROM source.community "
    "OR edge.target_community IS DISTINCT FROM target.community)"
).bindparams(
    bindparam("projection_id", type_=PG_UUID(as_uuid=True)),
    bindparam("affected_only", type_=Boolean()),
)


def delete_disappeared_edges(
    session: Session, *, projection_id: uuid.UUID, affected_only: bool
) -> int:
    """Drop edges the stage no longer produces or whose endpoint communities moved.

    Returns the total number of deleted edge rows across both statements.
    """
    params = {"projection_id": projection_id, "affected_only": affected_only}
    deleted = 0
    for statement in (_DELETE_ABSENT_EDGES_SQL, _DELETE_RECOMMUNITIZED_EDGES_SQL):
        deleted += cast(CursorResult[Any], session.execute(statement, params)).rowcount
    return deleted


# Keep indexed writes well below the per-statement deadline on I/O-bound stores.
_EDGE_INSERT_BATCH_SIZE = 5_000


def insert_projection_edges(
    session: Session,
    *,
    params: dict[str, object],
    progress_callback: Callable[..., None] | None = None,
) -> int:
    """Stage missing edges once, then write bounded pages in the same transaction."""
    session.execute(text("DROP TABLE IF EXISTS pg_temp.network_graph_projection_missing_edges"))
    session.execute(_stage_missing_edges_sql(), params)
    session.execute(
        text("CREATE UNIQUE INDEX ON network_graph_projection_missing_edges (sequence)")
    )
    session.execute(text("ANALYZE network_graph_projection_missing_edges"))
    total = int(
        session.execute(
            text("SELECT coalesce(max(sequence),0) FROM network_graph_projection_missing_edges")
        ).scalar_one()
    )
    inserted = 0
    while True:
        if progress_callback is not None:
            progress_callback(
                "insert_edges", items=inserted, total=total, current_sql="insert_edges"
            )
        if inserted == total:
            return inserted
        end = min(inserted + _EDGE_INSERT_BATCH_SIZE, total)
        result = session.execute(
            _insert_edge_batch_sql(),
            {
                **params,
                "after_sequence": inserted,
                "end_sequence": end,
            },
        )
        actual = cast(CursorResult[Any], result).rowcount
        if actual != end - inserted:
            raise RuntimeError(f"Graph edge page wrote {actual} rows; expected {end - inserted}")
        inserted = end


def _stage_missing_edges_sql():
    return text(
        """
        CREATE TEMP TABLE network_graph_projection_missing_edges ON COMMIT DROP AS
        WITH edge_candidates AS (
            SELECT
                relationship.relationship_id,
                relationship.from_entity_id,
                relationship.to_entity_id,
                relationship.relationship_type,
                -- Already classified by sql/stages.py from the raw
                -- relationship row; see projections/evidence.py for the rule.
                relationship.evidence_class,
                source_node.community AS source_community,
                target_node.community AS target_community,
                mod(
                    (hashtextextended(relationship.relationship_id::text, 9178)
                     & 9223372036854775807),
                    1000000000
                )::integer AS lod_rank
            FROM network_graph_projection_relationships_stage relationship
            JOIN network_graph_projection_nodes_stage source_node
              ON source_node.entity_id = relationship.from_entity_id
            JOIN network_graph_projection_nodes_stage target_node
              ON target_node.entity_id = relationship.to_entity_id
        )
        SELECT row_number() OVER () AS sequence,
            re.relationship_id,
            re.from_entity_id,
            re.to_entity_id,
            re.relationship_type,
            re.lod_rank,
            re.source_community,
            re.target_community,
            re.evidence_class
        FROM edge_candidates re
        WHERE NOT EXISTS (
            SELECT 1
            FROM network_graph_projection_edges existing
            WHERE existing.projection_id = :projection_id
              AND existing.relationship_id = re.relationship_id
              AND existing.from_entity_id = re.from_entity_id
              AND existing.to_entity_id = re.to_entity_id
              AND existing.relationship_type = re.relationship_type
              AND existing.source_community = re.source_community
              AND existing.target_community = re.target_community
              AND existing.intra_community = (re.source_community = re.target_community)
              AND existing.evidence_class = re.evidence_class
        )
        """
    ).bindparams(bindparam("projection_id", type_=PG_UUID(as_uuid=True)))


def _insert_edge_batch_sql():
    return _typed_sql(
        """
        INSERT INTO network_graph_projection_edges (
            id, tenant_id, created_at, updated_at, projection_id, relationship_id,
            from_entity_id, to_entity_id, relationship_type, lod_rank,
            source_community, target_community, intra_community, evidence_class
        )
        SELECT gen_random_uuid(), :tenant_id, now(), now(), :projection_id,
               relationship_id, from_entity_id, to_entity_id, relationship_type,
               lod_rank, source_community, target_community,
               source_community = target_community, evidence_class
        FROM network_graph_projection_missing_edges
        WHERE sequence > :after_sequence AND sequence <= :end_sequence
        """
    )


def _typed_sql(sql: str):
    binds: list[Any] = [
        bindparam("tenant_id", type_=PG_UUID(as_uuid=True)),
        bindparam("projection_id", type_=PG_UUID(as_uuid=True)),
    ]
    return text(sql).bindparams(*binds)
