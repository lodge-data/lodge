"""Support-quality aggregates for semantic relationship projection audits."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.shared import (
    jsonb_locator_present_sql,
    row_dict,
    rows,
    tenant_predicate_sql,
)
from backend.modules.ontology.projection_registry.deterministic_relationships import (
    SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
)


def semantic_fact_lift_support_quality(
    session: Session,
    project: Project,
    *,
    limit: int,
) -> dict[str, Any]:
    support_cte = _semantic_support_cte()
    rows_by_type = rows(
        session,
        f"""
        WITH semantic_support AS ({support_cte})
        SELECT
            relationship_type,
            count(*) FILTER (WHERE support_rows > 1)::bigint AS reinforced_edges,
            coalesce(sum(greatest(support_rows - 1, 0)), 0)::bigint
                AS reinforced_support_contributions,
            coalesce(
                sum(
                    CASE
                        WHEN distinct_evidence_locators > 1
                        THEN greatest(support_rows - 1, 0)
                        ELSE 0
                    END
                ),
                0
            )::bigint AS distinct_evidence_reinforced_support_contributions,
            count(*) FILTER (WHERE distinct_evidence_locators > 1)::bigint
                AS distinct_evidence_reinforced_edges,
            count(*) FILTER (
                WHERE evidence_located > distinct_evidence_locators
            )::bigint AS repeated_evidence_edges,
            coalesce(
                sum(greatest(evidence_located - distinct_evidence_locators, 0)),
                0
            )::bigint AS repeated_evidence_support_contributions
        FROM semantic_support
        GROUP BY relationship_type
        ORDER BY repeated_evidence_support_contributions DESC,
                 reinforced_edges DESC,
                 relationship_type ASC
        """,
        project,
        {
            "semantic_key": SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
            "semantic_prefix": f"{SEMANTIC_FACT_LIFT_PROJECTOR_KEY}:%",
        },
    )
    samples = rows(
        session,
        f"""
        WITH semantic_support AS ({support_cte})
        SELECT
            relationship_type,
            relationship_id,
            support_rows,
            evidence_located,
            distinct_evidence_locators,
            greatest(evidence_located - distinct_evidence_locators, 0)::bigint
                AS repeated_evidence_support_contributions
        FROM semantic_support
        WHERE evidence_located > distinct_evidence_locators
        ORDER BY repeated_evidence_support_contributions DESC,
                 support_rows DESC,
                 relationship_type ASC,
                 relationship_id ASC
        LIMIT :limit
        """,
        project,
        {
            "semantic_key": SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
            "semantic_prefix": f"{SEMANTIC_FACT_LIFT_PROJECTOR_KEY}:%",
            "limit": limit,
        },
    )
    payload = [row_dict(row) for row in rows_by_type]
    result: dict[str, Any] = {
        "by_relationship_type": payload,
        "repeated_evidence_samples": [row_dict(row) for row in samples],
        "reinforced_edges": sum(int(row.get("reinforced_edges") or 0) for row in payload),
        "reinforced_support_contributions": sum(
            int(row.get("reinforced_support_contributions") or 0) for row in payload
        ),
        "distinct_evidence_reinforced_support_contributions": sum(
            int(row.get("distinct_evidence_reinforced_support_contributions") or 0)
            for row in payload
        ),
        "distinct_evidence_reinforced_edges": sum(
            int(row.get("distinct_evidence_reinforced_edges") or 0) for row in payload
        ),
        "repeated_evidence_edges": sum(
            int(row.get("repeated_evidence_edges") or 0) for row in payload
        ),
        "repeated_evidence_support_contributions": sum(
            int(row.get("repeated_evidence_support_contributions") or 0) for row in payload
        ),
    }
    # Backward-compatible alias for older audit consumers. New callers should read
    # reinforced_support_contributions and repeated_evidence_support_contributions.
    result["duplicate_support_contributions"] = result["reinforced_support_contributions"]
    by_relationship_type = result["by_relationship_type"]
    if isinstance(by_relationship_type, list):
        for row in by_relationship_type:
            row["duplicate_support_contributions"] = row["reinforced_support_contributions"]
    return result


def _semantic_support_cte() -> str:
    return f"""
            SELECT
                relationship_type,
                relationship_id,
                count(*)::bigint AS support_rows,
                count(*) FILTER (
                    WHERE {jsonb_locator_present_sql("evidence_locator")}
                )::bigint AS evidence_located,
                count(DISTINCT evidence_locator) FILTER (
                    WHERE {jsonb_locator_present_sql("evidence_locator")}
                )::bigint AS distinct_evidence_locators
            FROM ontology_relationship_evidence c
            WHERE c.project_id = :project_id
              AND {tenant_predicate_sql("c")}
              AND c.status = 'active'
              AND c.relationship_id IS NOT NULL
              AND (
                c.projector_id = :semantic_key
                OR c.projector_id LIKE :semantic_prefix
              )
            GROUP BY relationship_type, relationship_id
    """


__all__ = ["semantic_fact_lift_support_quality"]
