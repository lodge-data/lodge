"""Resolution run coverage queries for ontology path audits."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.shared import (
    row_dict,
    rows,
    tenant_predicate_sql,
)


def active_entity_types_without_latest_run(
    session: Session,
    project: Project,
) -> list[dict[str, Any]]:
    result = rows(
        session,
        f"""
        WITH active_entity_types AS (
            SELECT e.entity_type AS entity_type_name, count(*)::bigint AS active_entities
            FROM entities e
            WHERE e.project_id = :project_id
              AND {tenant_predicate_sql("e")}
              AND e.archived_at IS NULL
            GROUP BY e.entity_type
        ),
        latest_runs AS (
            SELECT DISTINCT ON (r.contract_id)
                r.contract_id,
                r.status
            FROM entity_resolution_runs r
            WHERE r.project_id = :project_id
              AND {tenant_predicate_sql("r")}
            ORDER BY r.contract_id, r.started_at DESC NULLS LAST, r.created_at DESC
        )
        SELECT
            e.entity_type_name,
            e.active_entities,
            c.strategy AS contract_strategy,
            c.id AS contract_id
        FROM active_entity_types e
        JOIN entity_resolution_contracts c
          ON c.project_id = :project_id
         AND c.entity_type_name = e.entity_type_name
         AND c.enabled
         AND c.strategy <> 'disabled'
         AND {tenant_predicate_sql("c")}
        LEFT JOIN latest_runs r ON r.contract_id = c.id
        WHERE r.contract_id IS NULL
        ORDER BY e.active_entities DESC, e.entity_type_name ASC
        """,
        project,
    )
    return [row_dict(row) for row in result]


__all__ = ["active_entity_types_without_latest_run"]
