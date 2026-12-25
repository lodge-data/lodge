"""Projector/type summary collectors for ontology relationship audits."""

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


def relationship_contributions_by_projector_and_type(
    session: Session,
    project: Project,
    *,
    limit: int,
    relationships_are_known_valid: bool,
) -> list[dict[str, Any]]:
    contribution_rows = rows(
        session,
        _known_valid_sql() if relationships_are_known_valid else _validated_join_sql(),
        project,
        {"limit": limit},
    )
    return [row_dict(row) for row in contribution_rows]


def _known_valid_sql() -> str:
    return f"""
        {_active_contributions_cte()},
        relationship_support AS (
            SELECT
                projector_key,
                relationship_type,
                relationship_id,
                count(*)::bigint AS contributions,
                count(*) FILTER (WHERE has_source_asset)::bigint AS source_asset_bound,
                count(*) FILTER (WHERE has_evidence_locator)::bigint AS evidence_located,
                count(*) FILTER (WHERE has_source_locator)::bigint AS source_located,
                count(*) FILTER (WHERE has_lineage_locator)::bigint AS lineage_located
            FROM active_contributions
            WHERE relationship_id IS NOT NULL
            GROUP BY projector_key, relationship_type, relationship_id
        ),
        unbound_contributions AS (
            SELECT
                projector_key,
                relationship_type,
                count(*)::bigint AS contributions,
                count(*) FILTER (WHERE has_source_asset)::bigint AS source_asset_bound,
                count(*) FILTER (WHERE has_evidence_locator)::bigint AS evidence_located,
                count(*) FILTER (WHERE has_source_locator)::bigint AS source_located,
                count(*) FILTER (WHERE has_lineage_locator)::bigint AS lineage_located
            FROM active_contributions
            WHERE relationship_id IS NULL
            GROUP BY projector_key, relationship_type
        ),
        projector_type_counts AS (
            SELECT
                projector_key,
                relationship_type,
                sum(contributions)::bigint AS contributions,
                count(*)::bigint AS supported_edges,
                0::bigint AS unbound_contributions,
                sum(source_asset_bound)::bigint AS source_asset_bound,
                sum(evidence_located)::bigint AS evidence_located,
                sum(source_located)::bigint AS source_located,
                sum(lineage_located)::bigint AS lineage_located
            FROM relationship_support
            GROUP BY projector_key, relationship_type
            UNION ALL
            SELECT
                projector_key,
                relationship_type,
                contributions,
                0::bigint AS supported_edges,
                contributions AS unbound_contributions,
                source_asset_bound,
                evidence_located,
                source_located,
                lineage_located
            FROM unbound_contributions
        )
        SELECT
            projector_key,
            relationship_type,
            sum(contributions)::bigint AS contributions,
            sum(supported_edges)::bigint AS supported_edges,
            sum(unbound_contributions)::bigint AS unbound_contributions,
            sum(source_asset_bound)::bigint AS source_asset_bound,
            sum(evidence_located)::bigint AS evidence_located,
            sum(source_located)::bigint AS source_located,
            sum(lineage_located)::bigint AS lineage_located
        FROM projector_type_counts
        GROUP BY projector_key, relationship_type
        ORDER BY contributions DESC, projector_key ASC, relationship_type ASC
        LIMIT :limit
    """


def _validated_join_sql() -> str:
    return f"""
        {_active_contributions_cte()}
        SELECT
            c.projector_key,
            c.relationship_type,
            count(*)::bigint AS contributions,
            count(DISTINCT c.relationship_id) FILTER (WHERE r.id IS NOT NULL)::bigint
                AS supported_edges,
            count(*) FILTER (WHERE c.relationship_id IS NULL)::bigint AS unbound_contributions,
            count(*) FILTER (WHERE c.has_source_asset)::bigint AS source_asset_bound,
            count(*) FILTER (WHERE c.has_evidence_locator)::bigint AS evidence_located,
            count(*) FILTER (WHERE c.has_source_locator)::bigint AS source_located,
            count(*) FILTER (WHERE c.has_lineage_locator)::bigint AS lineage_located
        FROM active_contributions c
        LEFT JOIN entity_relationships r
          ON r.id = c.relationship_id
         AND r.project_id = :project_id
         AND {tenant_predicate_sql("r")}
        GROUP BY projector_key, c.relationship_type
        ORDER BY contributions DESC, projector_key ASC, c.relationship_type ASC
        LIMIT :limit
    """


def _active_contributions_cte() -> str:
    return f"""
        WITH active_contributions AS MATERIALIZED (
            SELECT
                coalesce(split_part(c.projector_id, ':', 1), '<null>') AS projector_key,
                c.relationship_type,
                c.relationship_id,
                (
                    c.source_asset_kind IS NOT NULL
                    AND c.source_asset_id IS NOT NULL
                ) AS has_source_asset,
                {jsonb_locator_present_sql("c.evidence_locator")} AS has_evidence_locator,
                {jsonb_locator_present_sql("c.source_locator")} AS has_source_locator,
                (
                    {jsonb_locator_present_sql("c.evidence_locator")}
                    OR {jsonb_locator_present_sql("c.source_locator")}
                ) AS has_lineage_locator
            FROM ontology_relationship_evidence c
            WHERE c.project_id = :project_id
              AND {tenant_predicate_sql("c")}
              AND c.status = 'active'
        )
    """


__all__ = ["relationship_contributions_by_projector_and_type"]
