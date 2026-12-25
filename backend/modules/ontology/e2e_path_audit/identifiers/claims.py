"""Identifier-claim collectors for ontology path audits."""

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


def identifier_claim_namespace_rows(
    session: Session,
    project: Project,
    *,
    limit: int,
) -> list[dict[str, Any]]:
    claim_rows = rows(
        session,
        f"""
        WITH missing_source_locators AS (
            SELECT
                c.entity_type_name,
                c.namespace_name,
                count(*)::bigint AS missing_source_locator_claims
            FROM entity_identifier_claims c
            JOIN entities e ON e.id = c.entity_id
             AND e.project_id = c.project_id
             AND ((e.tenant_id IS NULL AND c.tenant_id IS NULL) OR e.tenant_id = c.tenant_id)
             AND e.archived_at IS NULL
            WHERE c.project_id = :project_id
              AND {tenant_predicate_sql("c")}
              AND c.revoked_at IS NULL
              AND NOT {jsonb_locator_present_sql("c.source_locator")}
            GROUP BY c.entity_type_name, c.namespace_name
        )
        SELECT
            c.entity_type_name AS entity_type,
            c.namespace_name AS namespace,
            count(*) FILTER (WHERE e.archived_at IS NULL)::bigint AS active_claims,
            count(DISTINCT c.entity_id) FILTER (
                WHERE e.archived_at IS NULL
            )::bigint AS claimed_entities,
            (
                count(*) FILTER (WHERE e.archived_at IS NULL)
                - coalesce(max(missing_source_locators.missing_source_locator_claims), 0)
            )::bigint AS source_located
        FROM entity_identifier_claims c
        JOIN entities e ON e.id = c.entity_id
         AND e.project_id = c.project_id
         AND ((e.tenant_id IS NULL AND c.tenant_id IS NULL) OR e.tenant_id = c.tenant_id)
        LEFT JOIN missing_source_locators
          ON missing_source_locators.entity_type_name = c.entity_type_name
         AND missing_source_locators.namespace_name = c.namespace_name
        WHERE c.project_id = :project_id
          AND {tenant_predicate_sql("c")}
          AND c.revoked_at IS NULL
        GROUP BY c.entity_type_name, c.namespace_name
        ORDER BY active_claims DESC, entity_type ASC, namespace ASC
        LIMIT :limit
        """,
        project,
        {"limit": limit},
    )
    return [row_dict(row) for row in claim_rows]
