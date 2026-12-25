"""Current-run semantic fact-lift validation for ontology scale harnesses."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.e2e_scale.gates.semantic_lift_coverage import (
    semantic_fact_lift_output_coverage,
    semantic_fact_lift_output_failure_samples,
)
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    semantic_fact_lift_projector_id,
    tabular_relationship_projector_id,
)


def semantic_scope_validation(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    fixture: dict[str, Any],
) -> dict[str, Any]:
    semantic_fixture = dict(fixture.get("semantic_fact_lift") or {})
    output_coverage = semantic_fact_lift_output_coverage(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
    )
    output_failure_samples = (
        semantic_fact_lift_output_failure_samples(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            limit=5,
        )
        if output_coverage.get("configured_lifts_without_outputs")
        else []
    )
    if not semantic_fixture.get("enabled"):
        return {
            "enabled": False,
            "semantic_fact_lift_output_coverage": output_coverage,
            "semantic_fact_lift_output_failure_samples": output_failure_samples,
        }
    mapping_ids = dict(semantic_fixture.get("mapping_ids") or {})
    fact_mapping_id = mapping_ids.get("facts")
    expected_fact_rows = int(semantic_fixture.get("fact_rows") or 0)
    if not fact_mapping_id:
        return {
            "enabled": True,
            "expected_fact_rows": expected_fact_rows,
            "error": "missing fact mapping id",
            "semantic_fact_lift_output_coverage": output_coverage,
            "semantic_fact_lift_output_failure_samples": output_failure_samples,
        }
    fact_mapping_uuid = uuid.UUID(str(fact_mapping_id))
    tabular_projector_id = tabular_relationship_projector_id(fact_mapping_uuid)
    semantic_projector_id = semantic_fact_lift_projector_id(
        fact_mapping_uuid,
        "stress_authored_publication",
    )
    query_params = {
        "project_id": project_id,
        "tenant_id": tenant_id,
        "tabular_projector_id": tabular_projector_id,
        "semantic_projector_id": semantic_projector_id,
    }
    counts_row = session.execute(
        text(
            """
            SELECT
                count(*) FILTER (
                    WHERE c.projector_id = :tabular_projector_id
                )::bigint AS tabular_relationship_join_contributions,
                count(*) FILTER (
                    WHERE c.projector_id = :semantic_projector_id
                )::bigint AS semantic_fact_lift_contributions,
                count(DISTINCT c.relationship_id) FILTER (
                    WHERE c.projector_id = :semantic_projector_id
                      AND c.relationship_id IS NOT NULL
                )::bigint AS semantic_fact_lift_edges,
                count(*) FILTER (
                    WHERE c.projector_id = :semantic_projector_id
                      AND c.relationship_id IS NULL
                )::bigint AS semantic_fact_lift_unbound_contributions,
                count(*) FILTER (
                    WHERE c.projector_id = :semantic_projector_id
                      AND c.relationship_id IS NOT NULL
                      AND semantic_edge.id IS NULL
                )::bigint AS semantic_fact_lift_missing_relationships,
                (
                    count(*) FILTER (
                        WHERE c.projector_id = :semantic_projector_id
                          AND c.relationship_id IS NOT NULL
                    )
                    - count(DISTINCT c.relationship_id) FILTER (
                        WHERE c.projector_id = :semantic_projector_id
                          AND c.relationship_id IS NOT NULL
                    )
                )::bigint AS semantic_fact_lift_duplicate_support_contributions,
                count(*) FILTER (
                    WHERE c.projector_id = :semantic_projector_id
                      AND c.evidence_locator IS NOT NULL
                      AND c.evidence_locator != '{}'::jsonb
                      AND c.evidence_locator != 'null'::jsonb
                )::bigint AS semantic_fact_lift_evidence_located,
                count(*) FILTER (
                    WHERE c.projector_id = :semantic_projector_id
                      AND (
                        c.source_locator IS NULL
                        OR c.source_locator IN ('{}'::jsonb, 'null'::jsonb)
                      )
                )::bigint AS semantic_fact_lift_missing_source_locators,
                count(*) FILTER (
                    WHERE c.projector_id = :semantic_projector_id
                      AND (
                        c.evidence_locator IS NULL
                        OR c.evidence_locator IN ('{}'::jsonb, 'null'::jsonb)
                      )
                )::bigint AS semantic_fact_lift_missing_evidence_locators,
                count(*) FILTER (
                    WHERE c.projector_id = :semantic_projector_id
                      AND semantic_edge.id IS NOT NULL
                      AND (
                        semantic_edge.from_entity_id IS DISTINCT FROM c.from_entity_id
                        OR semantic_edge.to_entity_id IS DISTINCT FROM c.to_entity_id
                        OR semantic_edge.relationship_type IS DISTINCT FROM c.relationship_type
                      )
                )::bigint AS semantic_fact_lift_read_model_endpoint_mismatches,
                count(*) FILTER (
                    WHERE c.projector_id = :semantic_projector_id
                      AND semantic_edge.id IS NOT NULL
                      AND (
                        semantic_edge.source_asset_kind IS DISTINCT FROM c.source_asset_kind
                        OR semantic_edge.source_asset_id IS DISTINCT FROM c.source_asset_id
                        OR coalesce(semantic_edge.source_locator, '{}'::jsonb)
                           IS DISTINCT FROM coalesce(c.source_locator, '{}'::jsonb)
                      )
                )::bigint AS semantic_fact_lift_read_model_source_mismatches
            FROM ontology_relationship_evidence c
            LEFT JOIN entity_relationships semantic_edge
              ON semantic_edge.id = c.relationship_id
             AND semantic_edge.project_id = c.project_id
             AND (
                (:tenant_id IS NULL AND semantic_edge.tenant_id IS NULL)
                OR semantic_edge.tenant_id = :tenant_id
             )
            WHERE c.project_id = :project_id
              AND ((:tenant_id IS NULL AND c.tenant_id IS NULL) OR c.tenant_id = :tenant_id)
              AND c.status = 'active'
              AND c.projector_id IN (:tabular_projector_id, :semantic_projector_id)
            """
        ),
        query_params,
    ).one()
    endpoint_row = session.execute(
        text(
            """
            WITH semantic_contributions AS MATERIALIZED (
                SELECT
                    c.relationship_id,
                    c.from_entity_id AS contribution_from_entity_id,
                    c.to_entity_id AS contribution_to_entity_id,
                    semantic_edge.from_entity_id AS edge_from_entity_id,
                    semantic_edge.to_entity_id AS edge_to_entity_id,
                    CASE
                        WHEN (
                            c.relationship_properties #>>
                                '{_semantic_fact_lift,from_role_relationship_id}'
                        ) ~*
                            '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
                        THEN (
                            c.relationship_properties #>>
                                '{_semantic_fact_lift,from_role_relationship_id}'
                        )::uuid
                    END AS from_role_relationship_id,
                    CASE
                        WHEN (
                            c.relationship_properties #>>
                                '{_semantic_fact_lift,to_role_relationship_id}'
                        ) ~*
                            '^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$'
                        THEN (
                            c.relationship_properties #>>
                                '{_semantic_fact_lift,to_role_relationship_id}'
                        )::uuid
                    END AS to_role_relationship_id
                FROM ontology_relationship_evidence c
                LEFT JOIN entity_relationships semantic_edge
                  ON semantic_edge.id = c.relationship_id
                WHERE c.project_id = :project_id
                  AND ((:tenant_id IS NULL AND c.tenant_id IS NULL) OR c.tenant_id = :tenant_id)
                  AND c.status = 'active'
                  AND c.projector_id = :semantic_projector_id
            )
            SELECT
                count(*) FILTER (
                    WHERE sc.relationship_id IS NOT NULL
                      AND from_role_edge.id IS NOT NULL
                      AND to_role_edge.id IS NOT NULL
                )::bigint AS endpoint_validated_contributions,
                count(*) FILTER (
                    WHERE sc.relationship_id IS NOT NULL
                      AND (
                        from_role_edge.id IS NULL
                        OR to_role_edge.id IS NULL
                        OR sc.edge_from_entity_id IS DISTINCT FROM from_role_edge.to_entity_id
                        OR sc.edge_to_entity_id IS DISTINCT FROM to_role_edge.to_entity_id
                        OR sc.contribution_from_entity_id
                            IS DISTINCT FROM from_role_edge.to_entity_id
                        OR sc.contribution_to_entity_id
                            IS DISTINCT FROM to_role_edge.to_entity_id
                      )
                )::bigint AS endpoint_mismatch_contributions
            FROM semantic_contributions sc
            LEFT JOIN entity_relationships from_role_edge
              ON from_role_edge.id = sc.from_role_relationship_id
            LEFT JOIN entity_relationships to_role_edge
              ON to_role_edge.id = sc.to_role_relationship_id
            """
        ),
        query_params,
    ).one()
    semantic_contributions = int(counts_row.semantic_fact_lift_contributions or 0)
    semantic_edges = int(counts_row.semantic_fact_lift_edges or 0)
    duplicate_support = int(counts_row.semantic_fact_lift_duplicate_support_contributions or 0)
    evidence_located = int(counts_row.semantic_fact_lift_evidence_located or 0)
    return {
        "enabled": True,
        "fact_mapping_id": str(fact_mapping_uuid),
        "expected_fact_rows": expected_fact_rows,
        "expected_tabular_relationship_join_contributions": expected_fact_rows * 2,
        "expected_semantic_fact_lift_contributions": expected_fact_rows,
        "tabular_relationship_join_contributions": int(
            counts_row.tabular_relationship_join_contributions or 0
        ),
        "semantic_fact_lift_contributions": semantic_contributions,
        "semantic_fact_lift_edges": semantic_edges,
        "semantic_fact_lift_unbound_contributions": int(
            counts_row.semantic_fact_lift_unbound_contributions or 0
        ),
        "semantic_fact_lift_missing_relationships": int(
            counts_row.semantic_fact_lift_missing_relationships or 0
        ),
        "semantic_fact_lift_duplicate_support_contributions": duplicate_support,
        "semantic_fact_lift_evidence_located": evidence_located,
        "semantic_fact_lift_missing_source_locators": int(
            counts_row.semantic_fact_lift_missing_source_locators or 0
        ),
        "semantic_fact_lift_missing_evidence_locators": int(
            counts_row.semantic_fact_lift_missing_evidence_locators or 0
        ),
        "semantic_fact_lift_read_model_endpoint_mismatches": int(
            counts_row.semantic_fact_lift_read_model_endpoint_mismatches or 0
        ),
        "semantic_fact_lift_read_model_source_mismatches": int(
            counts_row.semantic_fact_lift_read_model_source_mismatches or 0
        ),
        "semantic_fact_lift_endpoint_validated_contributions": int(
            endpoint_row.endpoint_validated_contributions or 0
        ),
        "semantic_fact_lift_endpoint_mismatch_contributions": int(
            endpoint_row.endpoint_mismatch_contributions or 0
        ),
        "edge_materialization_ratio": (
            round((semantic_edges + duplicate_support) / semantic_contributions, 6)
            if semantic_contributions
            else None
        ),
        "distinct_edge_materialization_ratio": (
            round(semantic_edges / semantic_contributions, 6) if semantic_contributions else None
        ),
        "evidence_coverage_ratio": (
            round(evidence_located / semantic_contributions, 6) if semantic_contributions else None
        ),
        "semantic_fact_lift_output_coverage": output_coverage,
        "semantic_fact_lift_output_failure_samples": output_failure_samples,
    }


__all__ = ["semantic_scope_validation"]
