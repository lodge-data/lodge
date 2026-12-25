"""Repair missing active identifier-claim source locators from lineage edges."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.shared import base_params


def missing_identifier_claim_locator_health(
    session: Session,
    *,
    project: Project,
    limit: int,
) -> dict[str, Any]:
    summary = session.execute(
        text(_missing_locator_summary_sql()),
        base_params(project),
    ).mappings().one()
    top = session.execute(
        text(_missing_locator_top_sql()),
        {**base_params(project), "limit": limit},
    ).mappings().all()
    return {
        "summary": {
            "missing_source_locator_claims": int(
                summary["missing_source_locator_claims"] or 0
            ),
            "edge_repairable_claims": int(summary["edge_repairable_claims"] or 0),
            "unrepairable_claims": int(summary["unrepairable_claims"] or 0),
        },
        "top": [dict(row) for row in top],
    }


def repair_missing_identifier_claim_locators_for_project(
    session: Session,
    *,
    project: Project,
    actor_id: uuid.UUID | None,
) -> int:
    repaired_at = utcnow()
    result = session.execute(
        text(_repair_missing_locator_sql()),
        {
            **base_params(project),
            "actor_id": actor_id,
            "repaired_at": repaired_at,
        },
    )
    return len(result.fetchall())


def _missing_locator_summary_sql() -> str:
    return """
        WITH missing_claims AS MATERIALIZED (
            SELECT
                claim.id,
                claim.project_id,
                claim.tenant_id,
                claim.entity_id,
                claim.source_asset_kind,
                claim.source_asset_id
            FROM entity_identifier_claims claim
            WHERE claim.project_id = :project_id
              AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL)
                   OR claim.tenant_id = :tenant_id)
              AND claim.revoked_at IS NULL
              AND (
                claim.source_locator IS NULL
                OR claim.source_locator = '{}'::jsonb
                OR claim.source_locator = 'null'::jsonb
              )
        ),
        gaps AS (
            SELECT
                claim.id,
                edge.locator AS edge_locator
            FROM missing_claims claim
            JOIN entities entity
              ON entity.id = claim.entity_id
             AND entity.project_id = claim.project_id
             AND ((entity.tenant_id IS NULL AND claim.tenant_id IS NULL)
                  OR entity.tenant_id = claim.tenant_id)
             AND entity.archived_at IS NULL
            LEFT JOIN asset_edges edge
              ON edge.upstream_kind = claim.source_asset_kind
             AND edge.upstream_id = claim.source_asset_id
             AND edge.downstream_kind = 'entity'
             AND edge.downstream_id = claim.entity_id
             AND edge.edge_type = 'produces'
             AND ((edge.tenant_id IS NULL AND claim.tenant_id IS NULL)
                  OR edge.tenant_id = claim.tenant_id)
        )
        SELECT
            count(*)::bigint AS missing_source_locator_claims,
            count(*) FILTER (
                WHERE edge_locator IS NOT NULL
                  AND edge_locator != '{}'::jsonb
                  AND edge_locator != 'null'::jsonb
            )::bigint AS edge_repairable_claims,
            count(*) FILTER (
                WHERE edge_locator IS NULL
                   OR edge_locator = '{}'::jsonb
                   OR edge_locator = 'null'::jsonb
            )::bigint AS unrepairable_claims
        FROM gaps
        """


def _missing_locator_top_sql() -> str:
    return """
        WITH missing_claims AS MATERIALIZED (
            SELECT
                claim.project_id,
                claim.tenant_id,
                claim.entity_id,
                claim.source_asset_kind,
                claim.source_asset_id,
                claim.entity_type_name,
                claim.namespace_name
            FROM entity_identifier_claims claim
            WHERE claim.project_id = :project_id
              AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL)
                   OR claim.tenant_id = :tenant_id)
              AND claim.revoked_at IS NULL
              AND (
                claim.source_locator IS NULL
                OR claim.source_locator = '{}'::jsonb
                OR claim.source_locator = 'null'::jsonb
              )
        ),
        gaps AS (
            SELECT
                claim.entity_type_name,
                claim.namespace_name,
                edge.locator AS edge_locator
            FROM missing_claims claim
            JOIN entities entity
              ON entity.id = claim.entity_id
             AND entity.project_id = claim.project_id
             AND ((entity.tenant_id IS NULL AND claim.tenant_id IS NULL)
                  OR entity.tenant_id = claim.tenant_id)
             AND entity.archived_at IS NULL
            LEFT JOIN asset_edges edge
              ON edge.upstream_kind = claim.source_asset_kind
             AND edge.upstream_id = claim.source_asset_id
             AND edge.downstream_kind = 'entity'
             AND edge.downstream_id = claim.entity_id
             AND edge.edge_type = 'produces'
             AND ((edge.tenant_id IS NULL AND claim.tenant_id IS NULL)
                  OR edge.tenant_id = claim.tenant_id)
        )
        SELECT
            entity_type_name AS entity_type,
            namespace_name AS namespace,
            count(*)::bigint AS missing_source_locator_claims,
            count(*) FILTER (
                WHERE edge_locator IS NOT NULL
                  AND edge_locator != '{}'::jsonb
                  AND edge_locator != 'null'::jsonb
            )::bigint AS edge_repairable_claims
        FROM gaps
        GROUP BY entity_type_name, namespace_name
        ORDER BY missing_source_locator_claims DESC, entity_type ASC, namespace ASC
        LIMIT :limit
        """


def _repair_missing_locator_sql() -> str:
    return """
        WITH missing_claims AS MATERIALIZED (
            SELECT
                claim.id,
                claim.project_id,
                claim.tenant_id,
                claim.entity_id,
                claim.source_asset_kind,
                claim.source_asset_id
            FROM entity_identifier_claims claim
            WHERE claim.project_id = :project_id
              AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL)
                   OR claim.tenant_id = :tenant_id)
              AND claim.revoked_at IS NULL
              AND (
                claim.source_locator IS NULL
                OR claim.source_locator = '{}'::jsonb
                OR claim.source_locator = 'null'::jsonb
              )
        ),
        repairable AS (
            SELECT DISTINCT ON (claim.id)
                claim.id,
                edge.locator
            FROM missing_claims claim
            JOIN entities entity
              ON entity.id = claim.entity_id
             AND entity.project_id = claim.project_id
             AND ((entity.tenant_id IS NULL AND claim.tenant_id IS NULL)
                  OR entity.tenant_id = claim.tenant_id)
             AND entity.archived_at IS NULL
            JOIN asset_edges edge
              ON edge.upstream_kind = claim.source_asset_kind
             AND edge.upstream_id = claim.source_asset_id
             AND edge.downstream_kind = 'entity'
             AND edge.downstream_id = claim.entity_id
             AND edge.edge_type = 'produces'
             AND ((edge.tenant_id IS NULL AND claim.tenant_id IS NULL)
                  OR edge.tenant_id = claim.tenant_id)
             AND edge.locator IS NOT NULL
             AND edge.locator != '{}'::jsonb
             AND edge.locator != 'null'::jsonb
            ORDER BY claim.id, edge.created_at DESC, edge.id
        )
        UPDATE entity_identifier_claims claim
           SET source_locator = repairable.locator,
               updated_at = :repaired_at,
               metadata_json = coalesce(claim.metadata_json, '{}'::jsonb)
                   || jsonb_build_object(
                       'source_locator_repaired_from', 'asset_edge',
                       'source_locator_repaired_at', CAST(:repaired_at AS text),
                       'source_locator_repaired_by', CAST(:actor_id AS text)
                   )
        FROM repairable
        WHERE claim.id = repairable.id
        RETURNING claim.id
        """


__all__ = [
    "missing_identifier_claim_locator_health",
    "repair_missing_identifier_claim_locators_for_project",
]
