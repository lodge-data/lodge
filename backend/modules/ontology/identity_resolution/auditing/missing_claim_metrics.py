"""Metrics for entities missing contract-defined identity claims."""

from __future__ import annotations

from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_path_audit.shared import (
    base_params,
    tenant_predicate_sql,
)


def missing_entity_unique_claim_breakdown(
    session: Session,
    project: Project,
    *,
    entity_type: str,
    namespaces: list[str],
    include_source_composite_keys: bool = False,
) -> dict[str, int]:
    """Classify active entities missing contract entity-unique identifier claims."""

    if not namespaces:
        return {
            "missing_entities": 0,
            "source_mapping_entities": 0,
            "scoped_unresolved_target_entities": 0,
            "source_mapping_composite_key_entities": 0,
            "source_mapping_unexplained_entities": 0,
            "document_entities": 0,
            "document_duplicate_name_blocks": 0,
            "document_duplicate_name_entities": 0,
            "semantic_or_unscoped_entities": 0,
        }
    row = session.execute(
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
                    e.id,
                    e.source_mapping_id,
                    e.source_asset_kind,
                    nullif(lower(regexp_replace(trim(e.canonical_name), '\\s+', ' ', 'g')), '')
                        AS normalized_name,
                    (
                        e.properties::jsonb #>> '{{_tabular,unresolved_target}}'
                    ) = 'true' AS scoped_unresolved_target,
                    (
                        :include_source_composite_keys
                        AND e.source_mapping_id IS NOT NULL
                        AND e.source_identity_key IS NOT NULL
                        AND e.source_identity_key != ''
                    ) AS source_mapping_composite_key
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
                SELECT
                    normalized_name,
                    count(*)::bigint AS entity_count
                FROM missing
                WHERE source_asset_kind = 'document'
                  AND normalized_name IS NOT NULL
                GROUP BY normalized_name
                HAVING count(*) > 1
            ),
            missing_counts AS (
                SELECT
                    count(*)::bigint AS missing_entities,
                    count(*) FILTER (
                        WHERE source_mapping_id IS NOT NULL
                    )::bigint AS source_mapping_entities,
                    count(*) FILTER (
                        WHERE scoped_unresolved_target
                    )::bigint AS scoped_unresolved_target_entities,
                    count(*) FILTER (
                        WHERE source_mapping_id IS NOT NULL
                          AND source_mapping_composite_key
                    )::bigint AS source_mapping_composite_key_entities,
                    count(*) FILTER (
                        WHERE source_mapping_id IS NOT NULL
                          AND NOT coalesce(scoped_unresolved_target, false)
                          AND NOT source_mapping_composite_key
                    )::bigint AS source_mapping_unexplained_entities,
                    count(*) FILTER (
                        WHERE source_asset_kind = 'document'
                    )::bigint AS document_entities,
                    count(*) FILTER (
                        WHERE source_mapping_id IS NULL
                          AND coalesce(source_asset_kind, '') <> 'document'
                    )::bigint AS semantic_or_unscoped_entities
                FROM missing
            ),
            document_duplicate_counts AS (
                SELECT
                    count(*)::bigint AS document_duplicate_name_blocks,
                    coalesce(sum(entity_count), 0)::bigint
                        AS document_duplicate_name_entities
                FROM document_duplicate_names
            )
            SELECT
                missing_counts.missing_entities,
                missing_counts.source_mapping_entities,
                missing_counts.scoped_unresolved_target_entities,
                missing_counts.source_mapping_composite_key_entities,
                missing_counts.source_mapping_unexplained_entities,
                missing_counts.document_entities,
                document_duplicate_counts.document_duplicate_name_blocks,
                document_duplicate_counts.document_duplicate_name_entities,
                missing_counts.semantic_or_unscoped_entities
            FROM missing_counts
            CROSS JOIN document_duplicate_counts
            """
        ),
        {
            **base_params(project),
            "entity_type": entity_type,
            "namespaces": namespaces,
            "include_source_composite_keys": include_source_composite_keys,
        },
    ).one()
    return {
        "missing_entities": int(row.missing_entities or 0),
        "source_mapping_entities": int(row.source_mapping_entities or 0),
        "scoped_unresolved_target_entities": int(row.scoped_unresolved_target_entities or 0),
        "source_mapping_composite_key_entities": int(
            row.source_mapping_composite_key_entities or 0
        ),
        "source_mapping_unexplained_entities": int(row.source_mapping_unexplained_entities or 0),
        "document_entities": int(row.document_entities or 0),
        "document_duplicate_name_blocks": int(row.document_duplicate_name_blocks or 0),
        "document_duplicate_name_entities": int(row.document_duplicate_name_entities or 0),
        "semantic_or_unscoped_entities": int(row.semantic_or_unscoped_entities or 0),
    }
