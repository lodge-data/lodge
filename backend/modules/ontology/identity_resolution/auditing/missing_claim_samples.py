"""Bounded samples for entities missing contract identity claims."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.shared import (
    base_params,
    row_dict,
    tenant_predicate_sql,
)


def missing_entity_unique_claim_samples(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    namespaces: list[str],
    sample_size: int,
) -> list[dict[str, Any]]:
    if not namespaces or sample_size <= 0:
        return []
    rows = session.execute(
        text(
            f"""
            WITH active_claim_entities AS MATERIALIZED (
                SELECT DISTINCT c.entity_id
                FROM entity_identifier_claims c
                WHERE c.project_id = :project_id
                  AND {tenant_predicate_sql("c")}
                  AND c.revoked_at IS NULL
                  AND c.entity_id IS NOT NULL
                  AND c.entity_type_name = :entity_type
                  AND c.namespace_name = ANY(:namespaces)
            ),
            missing AS MATERIALIZED (
                SELECT
                    e.id AS entity_id,
                    e.canonical_name,
                    e.source_asset_kind,
                    e.source_asset_id,
                    e.source_mapping_id,
                    e.created_at,
                    nullif(
                        lower(regexp_replace(trim(e.canonical_name), '\\s+', ' ', 'g')),
                        ''
                    ) AS normalized_name,
                    (
                        e.properties::jsonb #>> '{{_tabular,unresolved_target}}'
                    ) = 'true' AS scoped_unresolved_target
                FROM entities e
                LEFT JOIN active_claim_entities
                  ON active_claim_entities.entity_id = e.id
                WHERE e.project_id = :project_id
                  AND {tenant_predicate_sql("e")}
                  AND e.entity_type = :entity_type
                  AND e.archived_at IS NULL
                  AND active_claim_entities.entity_id IS NULL
            ),
            document_duplicate_names AS MATERIALIZED (
                SELECT normalized_name
                FROM missing
                WHERE source_asset_kind = 'document'
                  AND normalized_name IS NOT NULL
                GROUP BY normalized_name
                HAVING count(*) > 1
            ),
            ranked_missing AS (
                SELECT
                    missing.entity_id,
                    missing.canonical_name,
                    missing.source_asset_kind,
                    missing.source_asset_id,
                    missing.source_mapping_id,
                    missing.scoped_unresolved_target,
                    document_duplicate_names.normalized_name IS NOT NULL
                        AS document_duplicate_name
                FROM missing
                LEFT JOIN document_duplicate_names
                  ON document_duplicate_names.normalized_name = missing.normalized_name
                ORDER BY
                    document_duplicate_name DESC,
                    scoped_unresolved_target ASC,
                    source_asset_kind ASC NULLS LAST,
                    created_at ASC,
                    entity_id ASC
                LIMIT :sample_size
            )
            SELECT *
            FROM ranked_missing
            """
        ),
        {
            **base_params(project),
            "entity_type": entity_type,
            "namespaces": namespaces,
            "sample_size": sample_size,
        },
    ).mappings()
    return [row_dict(row) for row in rows]


def missing_entity_unique_claim_samples_for_reasons(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    namespaces: list[str],
    sample_size: int,
    reasons: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    if not any(
        str(reason.get("reason") or "") == "missing_entity_unique_claims" for reason in reasons
    ):
        return []
    return missing_entity_unique_claim_samples(
        session,
        project,
        entity_type=entity_type,
        namespaces=namespaces,
        sample_size=sample_size,
    )
