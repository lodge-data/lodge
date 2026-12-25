"""Health checks for source-defined tabular identifier claims."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project


def duplicate_source_defined_claim_health(
    session: Session,
    *,
    project: Project,
    entity_type_name: str | None = None,
    limit: int = 25,
) -> dict[str, Any]:
    params = {
        "tenant_id": project.tenant_id,
        "project_id": project.id,
        "entity_type_name": entity_type_name,
        "limit": limit,
    }
    summary = session.execute(
        text(
            f"""
            WITH grouped AS ({duplicate_source_defined_claim_groups_sql()})
            SELECT
                count(*)::bigint AS duplicate_groups,
                coalesce(sum(claim_count - 1), 0)::bigint AS redundant_active_claims,
                max(claim_count)::bigint AS largest_group
            FROM grouped
            """
        ),
        params,
    ).mappings().one()
    top = session.execute(
        text(
            f"""
            WITH grouped AS ({duplicate_source_defined_claim_groups_sql()})
            SELECT
                entity_type_name,
                namespace_name,
                normalized_value,
                source_asset_kind,
                source_asset_id::text AS source_asset_id,
                mapping_id,
                source_column,
                row_key,
                claim_count
            FROM grouped
            ORDER BY claim_count DESC, entity_type_name, namespace_name
            LIMIT :limit
            """
        ),
        params,
    ).mappings().all()
    return {"summary": dict(summary), "top": [dict(row) for row in top]}


def duplicate_source_defined_claim_findings(
    health: dict[str, Any],
) -> list[dict[str, Any]]:
    summary = dict(health.get("summary") or {})
    redundant_active_claims = int(summary.get("redundant_active_claims") or 0)
    if redundant_active_claims <= 0:
        return []
    return [
        {
            "severity": "error",
            "code": "source_defined_identifier_claim_rerun_duplicates",
            "redundant_active_claims": redundant_active_claims,
            "duplicate_groups": int(summary.get("duplicate_groups") or 0),
            "largest_group": int(summary.get("largest_group") or 0),
            "message": (
                "Source-defined tabular identifier claims contain duplicate active "
                "rerun evidence rows. Run the source-defined claim cleanup before "
                "trusting scale or resolution measurements."
            ),
            "samples": list(health.get("top") or []),
        }
    ]


def project_with_duplicate_source_defined_claims(
    session: Session,
) -> Project | None:
    row = session.execute(
        text(
            f"""
            WITH grouped AS ({duplicate_source_defined_claim_groups_sql(project_filter=False)})
            SELECT grouped.project_id
            FROM grouped
            GROUP BY grouped.project_id
            ORDER BY count(*) DESC, grouped.project_id ASC
            LIMIT 1
            """
        )
    ).one_or_none()
    return session.get(Project, row[0]) if row is not None else None


def duplicate_source_defined_claim_groups_sql(*, project_filter: bool = True) -> str:
    project_predicate = "AND claim.project_id = :project_id" if project_filter else ""
    tenant_predicate = (
        "AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL) "
        "OR claim.tenant_id = :tenant_id)"
        if project_filter
        else ""
    )
    entity_type_predicate = (
        "AND (:entity_type_name IS NULL OR claim.entity_type_name = :entity_type_name)"
        if project_filter
        else ""
    )
    return f"""
        SELECT
            claim.project_id,
            claim.tenant_id,
            claim.entity_id,
            claim.entity_type_name,
            claim.namespace_name,
            claim.normalized_value,
            claim.source_asset_kind,
            claim.source_asset_id,
            claim.metadata_json->>'mapping_id' AS mapping_id,
            claim.metadata_json->>'source_column' AS source_column,
            claim.source_locator->>'row_key' AS row_key,
            count(*)::bigint AS claim_count
        FROM entity_identifier_claims claim
        WHERE claim.revoked_at IS NULL
          {project_predicate}
          {tenant_predicate}
          {entity_type_predicate}
          AND claim.entity_id IS NOT NULL
          AND claim.source_asset_id IS NOT NULL
          AND claim.source_locator IS NOT NULL
          AND claim.source_locator != 'null'::jsonb
          AND claim.source_locator ? 'row_key'
          AND claim.metadata_json->>'source' IN (
              'tabular_mapping.identity_resolution',
              'tabular_mapping.identity_resolution.backfill'
          )
          AND claim.metadata_json ? 'mapping_id'
          AND claim.metadata_json ? 'source_column'
        GROUP BY 1,2,3,4,5,6,7,8,9,10,11
        HAVING count(*) > 1
    """


__all__ = [
    "duplicate_source_defined_claim_findings",
    "duplicate_source_defined_claim_groups_sql",
    "duplicate_source_defined_claim_health",
    "project_with_duplicate_source_defined_claims",
]
