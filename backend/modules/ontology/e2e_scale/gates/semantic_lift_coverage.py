"""Aggregate coverage checks for source-defined semantic fact lifts."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.projection_registry.deterministic_relationships import (
    SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
)


def semantic_fact_lift_output_coverage(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> dict[str, Any]:
    """Return project-wide output coverage for active configured semantic lifts."""

    rows = _coverage_rows(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        limit=None,
        missing_only=False,
    )
    totals = {
        "configured_lifts": len(rows),
        "configured_lifts_with_materialized_rows": 0,
        "latest_materialized_rows": 0,
        "semantic_lift_contributions": 0,
        "semantic_lift_edges": 0,
        "configured_lifts_without_outputs": 0,
        "missing_output_latest_materialized_rows": 0,
    }
    for row in rows:
        latest_rows = int(row["latest_materialized_rows"] or 0)
        contributions = int(row["semantic_lift_contributions"] or 0)
        totals["latest_materialized_rows"] += latest_rows
        totals["semantic_lift_contributions"] += contributions
        totals["semantic_lift_edges"] += int(row["semantic_lift_edges"] or 0)
        if latest_rows > 0:
            totals["configured_lifts_with_materialized_rows"] += 1
            if contributions <= 0:
                totals["configured_lifts_without_outputs"] += 1
                totals["missing_output_latest_materialized_rows"] += latest_rows
    return {
        **totals,
        "by_lift": rows,
    }


def semantic_fact_lift_output_failure_samples(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    limit: int,
) -> list[dict[str, Any]]:
    """Return bounded configured semantic lifts that have source rows but no outputs."""

    return _coverage_rows(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        limit=max(0, limit),
        missing_only=True,
    )


def semantic_fact_lift_output_failures(coverage: dict[str, Any] | None) -> list[str]:
    if not coverage:
        return []
    missing = int(coverage.get("configured_lifts_without_outputs") or 0)
    if not missing:
        return []
    materialized_rows = int(coverage.get("missing_output_latest_materialized_rows") or 0)
    return [
        "source-defined semantic fact lifts have "
        f"{missing} configured lift(s) with materialized source rows and no outputs "
        f"across {materialized_rows} latest materialized row(s)"
    ]


def _coverage_rows(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    limit: int | None,
    missing_only: bool,
) -> list[dict[str, Any]]:
    query = _COVERAGE_SQL
    if missing_only:
        query += """
            WHERE latest_materialized_rows > 0
              AND semantic_lift_contributions = 0
        """
    query += """
        ORDER BY latest_materialized_rows DESC, mapping_name ASC, semantic_lift_key ASC
    """
    if limit is not None:
        query += " LIMIT :limit"
    rows = session.execute(
        text(query),
        {
            "project_id": project_id,
            "tenant_id": tenant_id,
            "semantic_projector_key": SEMANTIC_FACT_LIFT_PROJECTOR_KEY,
            "limit": limit,
        },
    ).mappings()
    return [
        {
            "mapping_id": str(row["mapping_id"]),
            "mapping_name": row["mapping_name"],
            "fact_entity_type": row["fact_entity_type"],
            "semantic_lift_key": row["semantic_lift_key"],
            "relationship_types": row["relationship_types"] or [],
            "latest_materialized_rows": int(row["latest_materialized_rows"] or 0),
            "semantic_lift_contributions": int(row["semantic_lift_contributions"] or 0),
            "semantic_lift_edges": int(row["semantic_lift_edges"] or 0),
        }
        for row in rows
    ]


_COVERAGE_SQL = """
WITH configured_lifts AS MATERIALIZED (
    SELECT
        m.id AS mapping_id,
        m.name AS mapping_name,
        m.mapping_config->>'entity_type' AS fact_entity_type,
        lift.value->>'key' AS semantic_lift_key,
        ARRAY(
            SELECT DISTINCT relationship.value->>'relationship_type'
            FROM jsonb_array_elements(
                coalesce(lift.value->'relationships', '[]'::jsonb)
            ) AS relationship(value)
            WHERE coalesce(relationship.value->>'relationship_type', '') != ''
            ORDER BY relationship.value->>'relationship_type'
        ) AS relationship_types
    FROM tabular_ontology_mappings m
    JOIN LATERAL jsonb_array_elements(
        coalesce(m.mapping_config->'semantic_fact_lifts', '[]'::jsonb)
    ) AS lift(value) ON true
    WHERE m.project_id = :project_id
      AND ((:tenant_id IS NULL AND m.tenant_id IS NULL) OR m.tenant_id = :tenant_id)
      AND m.status = 'active'
      AND coalesce(lift.value->>'key', '') != ''
),
latest_runs AS MATERIALIZED (
    SELECT DISTINCT ON (r.mapping_id)
        r.mapping_id,
        r.row_count::bigint AS latest_materialized_rows
    FROM tabular_ontology_materialization_runs r
    JOIN configured_lifts configured
      ON configured.mapping_id = r.mapping_id
    WHERE r.project_id = :project_id
      AND ((:tenant_id IS NULL AND r.tenant_id IS NULL) OR r.tenant_id = :tenant_id)
      AND r.status = 'completed'
    ORDER BY r.mapping_id, r.started_at DESC NULLS LAST, r.id DESC
),
semantic_outputs AS MATERIALIZED (
    SELECT
        configured.mapping_id,
        configured.semantic_lift_key,
        count(c.id)::bigint AS semantic_lift_contributions,
        count(DISTINCT c.relationship_id) FILTER (
            WHERE c.relationship_id IS NOT NULL
        )::bigint AS semantic_lift_edges
    FROM configured_lifts configured
    LEFT JOIN ontology_relationship_evidence c
      ON c.project_id = :project_id
     AND ((:tenant_id IS NULL AND c.tenant_id IS NULL) OR c.tenant_id = :tenant_id)
     AND c.status = 'active'
     AND c.projector_id = (
        :semantic_projector_key || ':' || configured.mapping_id::text || ':'
        || configured.semantic_lift_key
     )
    GROUP BY configured.mapping_id, configured.semantic_lift_key
)
SELECT
    configured.mapping_id,
    configured.mapping_name,
    configured.fact_entity_type,
    configured.semantic_lift_key,
    configured.relationship_types,
    coalesce(latest.latest_materialized_rows, 0)::bigint AS latest_materialized_rows,
    coalesce(outputs.semantic_lift_contributions, 0)::bigint
        AS semantic_lift_contributions,
    coalesce(outputs.semantic_lift_edges, 0)::bigint AS semantic_lift_edges
FROM configured_lifts configured
LEFT JOIN latest_runs latest
  ON latest.mapping_id = configured.mapping_id
LEFT JOIN semantic_outputs outputs
  ON outputs.mapping_id = configured.mapping_id
 AND outputs.semantic_lift_key = configured.semantic_lift_key
"""
