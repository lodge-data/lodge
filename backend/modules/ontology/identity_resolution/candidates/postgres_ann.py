"""PostgreSQL HNSW retrieval for the default embedding candidate backend."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.identity_resolution.candidates.candidate_pools import (
    CandidatePools,
    CrossProjectSides,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_custody import (
    CapturedAnnNeighbors,
    context_from_row,
)
from backend.modules.ontology.identity_resolution.candidates.embedding_scope_sql import (
    branch_scope_sql_params,
    embedding_tenant_predicate_sql,
)
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.identity_resolution.type_scope import (
    TypeCandidateScope,
)


def postgres_embedding_neighbors(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    model_version: str,
    scope: TypeCandidateScope,
    active_revision_id: uuid.UUID | None,
    safety_cap: int,
    max_distance: float,
    shard_count: int,
    shard_index: int,
    source_frontier_entity_ids: set[uuid.UUID] | None,
    ivfflat_probes: int | None,
    include_input_context: bool = False,
    cross: CrossProjectSides | None = None,
) -> list[Any] | CapturedAnnNeighbors:
    """Within-distance neighbours of every source embedding, nearest first.

    With ``cross`` the neighbours come from the neighbour pool only (another
    project's Main), canonicalised through that project's revision
    ``cross.neighbour_revision_id``.
    """

    pools = CandidatePools.resolve(
        tenant_id=tenant_id, project_id=project_id, scope=scope, cross=cross
    )
    if pools.bipartite and include_input_context:
        raise ValueError("governed model inputs are captured for within-project passes only")
    if ivfflat_probes is not None:
        session.execute(text("SET LOCAL ivfflat.probes = :probes"), {"probes": ivfflat_probes})
    session.execute(text("SET LOCAL hnsw.iterative_scan = 'strict_order'"))
    tenant_predicate = embedding_tenant_predicate_sql(tenant_id)
    source_frontier_predicate = (
        "TRUE"
        if source_frontier_entity_ids is None
        else "COALESCE(source_membership.canonical_entity_id, a.entity_id) "
        "= ANY(CAST(:source_frontier_entity_ids AS uuid[]))"
    )
    source, neighbour = pools.source, pools.neighbour
    neighbour_memberships = "effective_revision_memberships"
    neighbour_membership_cte = ""
    if pools.bipartite:
        neighbour_memberships = "neighbour_revision_memberships"
        neighbour_membership_cte = (
            effective_revision_membership_cte(
                revision_param="neighbour_active_revision_id",
                chain_name="neighbour_revision_chain",
                membership_name=neighbour_memberships,
                include_self_overrides=True,
            )
            + ","
        )
    query = f"""
            WITH RECURSIVE
            {effective_revision_membership_cte(include_self_overrides=True)},
            {neighbour_membership_cte}
            source_embeddings AS MATERIALIZED (
                SELECT
                    a.entity_id,
                    COALESCE(source_membership.canonical_entity_id, a.entity_id)
                        AS canonical_entity_id,
                    -- Resolve the frontier before lateral searches and copy each
                    -- float32 vector once, avoiding repeated TOAST fetches.
                    a.embedding::real[]::vector AS embedding
                FROM entity_embeddings a
                JOIN entities source_entity ON source_entity.id = a.entity_id
                LEFT JOIN effective_revision_memberships source_membership
                  ON source_membership.member_entity_id = a.entity_id
                WHERE {source.embedding_predicate("a")}
                  AND a.model_version = :model_version
                  AND {tenant_predicate.format(alias="a")}
                  AND {source.entity_predicate("source_entity")}
                  AND {source_frontier_predicate}
                  AND (
                        :shard_count = 1
                        OR (((hashtext(a.entity_id::text) % :shard_count) + :shard_count)
                            % :shard_count) = :shard_index
                      )
            ),
            -- Keep neighbor metadata joins from multiplying vector searches.
            nearest_per_source AS MATERIALIZED (
                SELECT a.entity_id AS left_id,
                       a.canonical_entity_id AS left_canonical_id,
                       nearest.entity_id AS right_id,
                       nearest.distance
                FROM source_embeddings a
                CROSS JOIN LATERAL (
                    SELECT
                        b.entity_id,
                        b.embedding <=> a.embedding AS distance
                    FROM entity_embeddings b
                    JOIN entities target_entity ON target_entity.id = b.entity_id
                    WHERE {neighbour.embedding_predicate("b")}
                      AND b.model_version = :model_version
                      AND {tenant_predicate.format(alias="b")}
                      AND {neighbour.entity_predicate("target_entity")}
                      AND b.entity_id <> a.entity_id
                      AND (b.embedding <=> a.embedding) <= :max_distance
                    ORDER BY b.embedding <=> a.embedding
                    LIMIT :safety_cap
                ) nearest
            )
            SELECT nearest.left_id,
                   nearest.left_canonical_id,
                   nearest.right_id,
                   COALESCE(neighbour_membership.canonical_entity_id, nearest.right_id)
                       AS right_canonical_id,
                   nearest.distance
            FROM nearest_per_source nearest
            JOIN entities neighbour_entity ON neighbour_entity.id = nearest.right_id
            LEFT JOIN {neighbour_memberships} neighbour_membership
              ON neighbour_membership.member_entity_id = nearest.right_id
            WHERE {neighbour.entity_predicate("neighbour_entity")}
            ORDER BY nearest.left_id, nearest.distance
            """
    if include_input_context:
        # Both the neighborhood and its complete ranking pool use one MVCC snapshot.
        query = f"""WITH neighbors AS ({query})
            SELECT 'neighbor' AS row_kind, n.*,
                   NULL::uuid AS input_entity_id, NULL::uuid AS input_request_id,
                   NULL::text AS input_rendered_hash, NULL::text AS input_vector_sha256,
                   NULL::uuid AS input_branch_id
            FROM neighbors n
            UNION ALL
            SELECT 'input', NULL::uuid, NULL::uuid, NULL::uuid, NULL::uuid,
                   NULL::double precision, b.entity_id, b.inference_request_id,
                   b.rendered_hash, encode(sha256(vector_send(b.embedding)), 'hex'),
                   b.project_branch_id
            FROM entity_embeddings b
            JOIN entities pool_entity ON pool_entity.id = b.entity_id
            WHERE {source.embedding_predicate("b")}
              AND b.model_version = :model_version
              AND {tenant_predicate.format(alias="b")}
              AND {source.entity_predicate("pool_entity")}
        """
    rows = session.execute(
        text(query),
        {
            "model_version": model_version,
            "safety_cap": safety_cap,
            "max_distance": max_distance,
            "shard_count": shard_count,
            "shard_index": shard_index,
            "active_revision_id": active_revision_id,
            "neighbour_active_revision_id": cross.neighbour_revision_id if cross else None,
            "source_frontier_entity_ids": (
                sorted(source_frontier_entity_ids)
                if source_frontier_entity_ids is not None
                else None
            ),
            **pools.params(),
            **branch_scope_sql_params(),
        },
    ).all()
    if include_input_context:
        neighbors = sorted(
            (row for row in rows if row.row_kind == "neighbor"),
            key=lambda row: (row.left_id, row.distance),
        )
        return CapturedAnnNeighbors(
            neighbors,
            [context_from_row(row) for row in rows if row.row_kind == "input"],
        )
    return list(rows)


__all__ = ["postgres_embedding_neighbors"]
