"""Combined identifier-claim quality metrics for accuracy audits."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.auditing.accuracy_metrics import (
    _tenant_predicate_sql,
    base_params,
)


def identifier_claim_quality_by_namespace(
    session: Session,
    project: Project,
    *,
    entity_type: str,
) -> dict[str, dict[str, dict[str, Any]]]:
    rows = session.execute(
        text(
            f"""
            WITH active_entities AS MATERIALIZED (
                SELECT e.id
                FROM entities e
                WHERE e.project_id = :project_id
                  AND {_tenant_predicate_sql("e")}
                  AND e.entity_type = :entity_type
                  AND e.archived_at IS NULL
            ),
            entity_total AS (
                SELECT count(*)::bigint AS entity_count
                FROM active_entities
            ),
            active_claims AS MATERIALIZED (
                SELECT
                    c.namespace_name,
                    c.entity_id,
                    c.normalized_value
                FROM entity_identifier_claims c
                JOIN active_entities e ON e.id = c.entity_id
                WHERE c.project_id = :project_id
                  AND {_tenant_predicate_sql("c")}
                  AND c.revoked_at IS NULL
                  AND c.entity_id IS NOT NULL
                  AND c.entity_type_name = :entity_type
            ),
            coverage AS (
                SELECT
                    namespace_name,
                    count(*)::bigint AS claim_count,
                    count(DISTINCT entity_id)::bigint AS entities_with_claim,
                    count(DISTINCT normalized_value)::bigint AS distinct_values
                FROM active_claims
                GROUP BY namespace_name
            ),
            duplicate_values AS (
                SELECT
                    namespace_name,
                    normalized_value,
                    count(DISTINCT entity_id)::bigint AS entity_count
                FROM active_claims
                GROUP BY namespace_name, normalized_value
                HAVING count(DISTINCT entity_id) > 1
            ),
            duplicate_summary AS (
                SELECT
                    namespace_name,
                    count(*)::bigint AS duplicate_blocks,
                    sum(entity_count)::bigint AS duplicate_entities,
                    max(entity_count)::bigint AS largest_block
                FROM duplicate_values
                GROUP BY namespace_name
            ),
            conflicting_entity_values AS (
                SELECT
                    namespace_name,
                    entity_id,
                    count(DISTINCT normalized_value)::bigint AS value_count
                FROM active_claims
                GROUP BY namespace_name, entity_id
                HAVING count(DISTINCT normalized_value) > 1
            ),
            conflict_summary AS (
                SELECT
                    namespace_name,
                    count(*)::bigint AS entities_with_conflicts,
                    max(value_count)::bigint AS largest_value_count
                FROM conflicting_entity_values
                GROUP BY namespace_name
            ),
            namespaces AS (
                SELECT namespace_name FROM coverage
                UNION
                SELECT namespace_name FROM duplicate_summary
                UNION
                SELECT namespace_name FROM conflict_summary
            )
            SELECT
                namespaces.namespace_name,
                coverage.claim_count,
                coverage.entities_with_claim,
                coverage.distinct_values,
                duplicate_summary.duplicate_blocks,
                duplicate_summary.duplicate_entities,
                duplicate_summary.largest_block,
                conflict_summary.entities_with_conflicts,
                conflict_summary.largest_value_count,
                entity_total.entity_count AS total_entities
            FROM namespaces
            CROSS JOIN entity_total
            LEFT JOIN coverage ON coverage.namespace_name = namespaces.namespace_name
            LEFT JOIN duplicate_summary
              ON duplicate_summary.namespace_name = namespaces.namespace_name
            LEFT JOIN conflict_summary
              ON conflict_summary.namespace_name = namespaces.namespace_name
            ORDER BY namespaces.namespace_name ASC
            """
        ),
        {**base_params(project), "entity_type": entity_type},
    ).all()
    coverage: dict[str, dict[str, Any]] = {}
    duplicates: dict[str, dict[str, Any]] = {}
    conflicts: dict[str, dict[str, Any]] = {}
    for row in rows:
        namespace = str(row.namespace_name)
        entities_with_claim = int(row.entities_with_claim or 0)
        total_entities = int(row.total_entities or 0)
        coverage[namespace] = {
            "claim_count": int(row.claim_count or 0),
            "entities_with_claim": entities_with_claim,
            "distinct_values": int(row.distinct_values or 0),
            "coverage_ratio": _ratio(entities_with_claim, total_entities),
        }
        if int(row.duplicate_blocks or 0) > 0:
            duplicates[namespace] = {
                "duplicate_blocks": int(row.duplicate_blocks or 0),
                "duplicate_entities": int(row.duplicate_entities or 0),
                "largest_block": int(row.largest_block or 0),
            }
        if int(row.entities_with_conflicts or 0) > 0:
            conflicts[namespace] = {
                "entities_with_conflicts": int(row.entities_with_conflicts or 0),
                "largest_value_count": int(row.largest_value_count or 0),
            }
    return {
        "coverage": coverage,
        "duplicate_identifier_blocks": duplicates,
        "conflicting_claim_entities": conflicts,
    }


def _ratio(numerator: int, denominator: int) -> float:
    if denominator <= 0:
        return 0.0
    return round(numerator / denominator, 6)
