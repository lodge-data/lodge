"""Changed graph component discovery over one canonical relationship snapshot."""

from __future__ import annotations

from sqlalchemy import bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PG_UUID
from sqlalchemy.sql.sqltypes import String
from sqlmodel import Session

from backend.core.network.projections.sql.stages import (
    prepare_projection_full_refresh_affected_entity_stage,
)
from backend.core.ontology.branch_scope import branch_resource_overlay_predicate_sql
from backend.models.workspaces.network_graph_projections import NetworkGraphProjection


def changed_relationship_probe(
    session: Session, *, projection: NetworkGraphProjection, params: dict[str, object]
) -> tuple[int, int]:
    """Observe a bounded changed-row count and the broad-refresh threshold.

    This is a work-selection heuristic, never a freshness decision: either
    path reconciles the same visible graph. Count only up to the threshold in
    the already scoped canonical snapshot instead of scanning it again in the
    source reader. Timestamp ties remain changes, as in affected discovery.
    Entity-only changes deliberately keep the existing incremental path.
    """
    # The absolute ceiling bounds discovery work even for very large graphs.
    # Neither value asserts a measured crossover; telemetry records both.
    threshold = min(50_000, max(1, (projection.edge_count + 9) // 10))
    observed = int(
        session.execute(
            text("""
                SELECT count(*)
                FROM (
                    SELECT 1 FROM network_graph_projection_relationship_inputs
                    WHERE updated_at >= :inputs_as_of
                    LIMIT :threshold
                ) changed
            """),
            {"threshold": threshold, "inputs_as_of": params["inputs_as_of"]},
        ).scalar_one()
    )
    return observed, threshold


def prepare_projection_affected_entity_stage(
    session: Session,
    *,
    projection: NetworkGraphProjection,
    params: dict[str, object],
) -> None:
    """Expand changed endpoints over old and current edges in SQL only."""

    if params.get("affected_only") is False:
        prepare_projection_full_refresh_affected_entity_stage(session)
        return

    session.execute(text("DROP TABLE IF EXISTS pg_temp.network_graph_projection_affected_entities"))
    relationship_scope = branch_resource_overlay_predicate_sql(
        "rel",
        resource_kind="relationship",
    )
    affected_sql = text(
        f"""
            CREATE TEMP TABLE network_graph_projection_affected_entities
            ON COMMIT DROP AS
            WITH RECURSIVE current_edges AS (
                SELECT rel.from_entity_id, rel.to_entity_id
                FROM network_graph_projection_relationship_inputs rel
                WHERE rel.project_id = :project_id
                  AND ((:tenant_id IS NULL AND rel.tenant_id IS NULL) OR rel.tenant_id = :tenant_id)
                  AND {relationship_scope}
                  AND rel.updated_at >= :inputs_as_of
                UNION
                SELECT edge.from_entity_id, edge.to_entity_id
                FROM network_graph_projection_edges edge
                WHERE edge.projection_id = :projection_id
                  AND NOT EXISTS (
                      SELECT 1
                      FROM network_graph_projection_relationship_inputs rel
                      WHERE rel.id = edge.relationship_id
                        AND rel.from_entity_id = edge.from_entity_id
                        AND rel.to_entity_id = edge.to_entity_id
                        AND {relationship_scope}
                  )
            ), seeds(entity_id) AS (
                SELECT entity.id FROM entities entity
                WHERE entity.project_id = :project_id
                  AND ((:tenant_id IS NULL AND entity.tenant_id IS NULL)
                       OR entity.tenant_id = :tenant_id)
                  AND entity.updated_at >= :inputs_as_of
                UNION
                -- A hard-deleted or branch-shadowed isolated node has no
                -- current source row and no edge endpoint to seed it. Compare
                -- the committed projection with the exact branch-visible,
                -- projectable entity scope so incremental refresh deletes it.
                SELECT node.entity_id
                FROM network_graph_projection_nodes node
                WHERE node.projection_id = :projection_id
                  AND NOT EXISTS (
                    SELECT 1
                    FROM entities entity
                    WHERE entity.id = node.entity_id
                      AND entity.project_id = :project_id
                      AND ((:tenant_id IS NULL AND entity.tenant_id IS NULL)
                           OR entity.tenant_id = :tenant_id)
                      AND entity.archived_at IS NULL
                      AND {branch_resource_overlay_predicate_sql("entity", resource_kind="entity")}
                      AND (cardinality(:entity_types) = 0
                           OR entity.entity_type = ANY(:entity_types))
                      AND NOT entity.entity_type = ANY(:excluded_entity_types)
                      AND NOT EXISTS (
                        SELECT 1 FROM unnest(:excluded_prefixes) AS prefix(value)
                        WHERE entity.entity_type LIKE prefix.value || '%'
                      )
                  )
                UNION
                SELECT from_entity_id FROM current_edges
                UNION
                SELECT to_entity_id FROM current_edges
            ), edges AS (
                SELECT rel.from_entity_id, rel.to_entity_id
                FROM network_graph_projection_relationship_inputs rel
                WHERE rel.project_id = :project_id
                  AND ((:tenant_id IS NULL AND rel.tenant_id IS NULL) OR rel.tenant_id = :tenant_id)
                  AND rel.review_status IN ('accepted', 'manual_asserted')
                  AND {branch_resource_overlay_predicate_sql("rel", resource_kind="relationship")}
                UNION
                SELECT edge.from_entity_id, edge.to_entity_id
                FROM network_graph_projection_edges edge
                WHERE edge.projection_id = :projection_id
            ), reachable(entity_id) AS (
                SELECT entity_id FROM seeds
                UNION
                SELECT CASE WHEN edge.from_entity_id = reachable.entity_id
                            THEN edge.to_entity_id ELSE edge.from_entity_id END
                FROM edges edge
                JOIN reachable ON reachable.entity_id IN (edge.from_entity_id, edge.to_entity_id)
            )
            SELECT DISTINCT entity_id FROM reachable
            """
    ).bindparams(
        bindparam("tenant_id", type_=PG_UUID(as_uuid=True)),
        bindparam("project_id", type_=PG_UUID(as_uuid=True)),
        bindparam("current_project_branch_id", type_=PG_UUID(as_uuid=True)),
        bindparam("projection_id", type_=PG_UUID(as_uuid=True)),
        bindparam("entity_types", type_=ARRAY(String())),
        bindparam("excluded_entity_types", type_=ARRAY(String())),
        bindparam("excluded_prefixes", type_=ARRAY(String())),
    )
    session.execute(affected_sql, params)
    session.execute(
        text(
            "CREATE UNIQUE INDEX network_graph_projection_affected_entities_id_idx "
            "ON network_graph_projection_affected_entities (entity_id)"
        )
    )
