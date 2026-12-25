"""Unstructured document projection validation for ontology scale harnesses."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.ontology.e2e_scale.unstructured.claims import (
    document_hard_identifier_claim_coverage,
)
from backend.modules.ontology.e2e_scale.unstructured.context import (
    document_source_context_identifier_coverage,
    document_source_context_identifier_failure_samples,
)
from backend.modules.ontology.e2e_scale.unstructured.entity_integrity import (
    document_entity_integrity,
)
from backend.modules.ontology.e2e_scale.unstructured.failures import (
    unstructured_scope_failures as _unstructured_scope_failures,
)
from backend.modules.ontology.e2e_scale.unstructured.queue import (
    document_entity_execution_queue_health,
)
from backend.modules.ontology.source_entities.reuse import (
    document_projection_duplicate_blocks,
)


def unstructured_scope_validation(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    sample_size: int,
) -> dict[str, Any]:
    """Validate document-backed projection invariants at project scale."""

    project = session.get(Project, project_id)
    if project is None:
        return {"enabled": False, "error": "project not found"}

    entity_integrity = document_entity_integrity(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
    )
    queue_health = document_entity_execution_queue_health(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
    )
    claim_coverage = document_hard_identifier_claim_coverage(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
    )
    source_context_coverage = document_source_context_identifier_coverage(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
    )
    cross_document_count = _cross_document_same_name_merge_count(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
    )
    cross_document_samples = (
        _cross_document_same_name_merge_samples(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            limit=sample_size,
        )
        if cross_document_count
        else []
    )
    duplicate_blocks = document_projection_duplicate_blocks(
        session,
        project=project,
        limit=sample_size,
    )
    relationship_integrity = _document_relationship_integrity(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
    )
    return {
        "enabled": True,
        **entity_integrity,
        "document_hard_identifier_claim_coverage": claim_coverage,
        "document_source_context_identifier_coverage": source_context_coverage,
        "document_source_context_identifier_failure_samples": (
            document_source_context_identifier_failure_samples(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                limit=sample_size,
            )
            if source_context_coverage.get("missing_source_context_identifier_claims")
            else []
        ),
        "document_entity_execution_queue": queue_health,
        "document_relationships": relationship_integrity["document_relationships"],
        "document_relationship_contributions": relationship_integrity[
            "document_relationship_contributions"
        ],
        "document_relationship_unbound_contributions": relationship_integrity[
            "unbound_contributions"
        ],
        "document_relationship_missing_relationships": relationship_integrity[
            "missing_relationships"
        ],
        "document_relationship_missing_source_locators": relationship_integrity[
            "missing_source_locators"
        ],
        "document_relationship_missing_evidence_locators": relationship_integrity[
            "missing_evidence_locators"
        ],
        "document_relationship_missing_or_archived_endpoints": relationship_integrity[
            "missing_or_archived_endpoints"
        ],
        "document_relationship_read_model_endpoint_mismatches": relationship_integrity[
            "read_model_endpoint_mismatches"
        ],
        "document_relationship_read_model_source_mismatches": relationship_integrity[
            "read_model_source_mismatches"
        ],
        "document_relationship_missing_source_documents": relationship_integrity[
            "missing_source_documents"
        ],
        "document_relationship_missing_evidence_chunks": relationship_integrity[
            "missing_evidence_chunks"
        ],
        "document_relationship_endpoint_source_document_mismatches": relationship_integrity[
            "endpoint_source_document_mismatches"
        ],
        "document_relationship_self_loops": relationship_integrity["self_loops"],
        "cross_document_same_name_merges_without_hard_ids": cross_document_count,
        "cross_document_same_name_merge_samples": cross_document_samples,
        "same_document_non_person_duplicate_blocks": len(duplicate_blocks),
        "same_document_non_person_duplicate_samples": [
            {
                "entity_type": block.entity_type,
                "source_asset_id": str(block.source_asset_id),
                "write_scope": block.write_scope,
                "normalized_name": block.normalized_name,
                "entity_ids": [str(entity_id) for entity_id in block.entity_ids],
            }
            for block in duplicate_blocks
        ],
    }


def _document_relationship_integrity(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> dict[str, int]:
    row = session.execute(
        text(
            """
            SELECT
                count(DISTINCT r.id)::bigint AS document_relationships,
                count(c.id)::bigint AS document_relationship_contributions,
                count(c.id) FILTER (WHERE c.relationship_id IS NULL)::bigint
                    AS unbound_contributions,
                count(c.id) FILTER (
                    WHERE c.relationship_id IS NOT NULL AND r.id IS NULL
                )::bigint AS missing_relationships,
                count(c.id) FILTER (
                    WHERE c.source_locator IS NULL
                       OR c.source_locator IN ('{}'::jsonb, 'null'::jsonb)
                )::bigint AS missing_source_locators,
                count(c.id) FILTER (
                    WHERE c.evidence_locator IS NULL
                       OR c.evidence_locator IN ('{}'::jsonb, 'null'::jsonb)
                )::bigint AS missing_evidence_locators,
                count(c.id) FILTER (
                    WHERE f.id IS NULL
                       OR t.id IS NULL
                )::bigint AS missing_or_archived_endpoints,
                count(c.id) FILTER (
                    WHERE r.id IS NOT NULL
                      AND (
                        r.from_entity_id IS DISTINCT FROM c.from_entity_id
                        OR r.to_entity_id IS DISTINCT FROM c.to_entity_id
                        OR r.relationship_type IS DISTINCT FROM c.relationship_type
                      )
                )::bigint AS read_model_endpoint_mismatches,
                count(c.id) FILTER (
                    WHERE r.id IS NOT NULL
                      AND (
                        r.source_asset_kind IS DISTINCT FROM c.source_asset_kind
                        OR r.source_asset_id IS DISTINCT FROM c.source_asset_id
                        OR coalesce(r.source_locator, '{}'::jsonb)
                           IS DISTINCT FROM coalesce(c.source_locator, '{}'::jsonb)
                      )
                )::bigint AS read_model_source_mismatches,
                count(c.id) FILTER (WHERE d.id IS NULL)::bigint
                    AS missing_source_documents,
                count(c.id) FILTER (WHERE evidence_chunk.id IS NULL)::bigint
                    AS missing_evidence_chunks,
                count(c.id) FILTER (
                    WHERE from_document_entity.id IS NULL
                       OR to_document_entity.id IS NULL
                )::bigint AS endpoint_source_document_mismatches,
                count(c.id) FILTER (WHERE c.from_entity_id = c.to_entity_id)::bigint
                    AS self_loops
            FROM ontology_relationship_evidence c
            LEFT JOIN entity_relationships r
              ON r.id = c.relationship_id
             AND r.project_id = c.project_id
             AND ((:tenant_id IS NULL AND r.tenant_id IS NULL) OR r.tenant_id = :tenant_id)
            LEFT JOIN entities f
              ON f.id = c.from_entity_id
             AND f.project_id = c.project_id
             AND ((:tenant_id IS NULL AND f.tenant_id IS NULL) OR f.tenant_id = :tenant_id)
             AND f.archived_at IS NULL
            LEFT JOIN entities t
              ON t.id = c.to_entity_id
             AND t.project_id = c.project_id
             AND ((:tenant_id IS NULL AND t.tenant_id IS NULL) OR t.tenant_id = :tenant_id)
             AND t.archived_at IS NULL
            LEFT JOIN documents d
              ON d.id = c.source_asset_id
             AND d.project_id = c.project_id
             AND ((:tenant_id IS NULL AND d.tenant_id IS NULL) OR d.tenant_id = :tenant_id)
            LEFT JOIN document_chunks evidence_chunk
              ON evidence_chunk.document_id = c.source_asset_id
             AND evidence_chunk.id::text = coalesce(
                c.evidence_locator ->> 'chunk_id',
                c.source_locator ->> 'chunk_id'
             )
            LEFT JOIN entity_document_contributions from_document_entity
              ON from_document_entity.project_id = c.project_id
             AND (
                (:tenant_id IS NULL AND from_document_entity.tenant_id IS NULL)
                OR from_document_entity.tenant_id = :tenant_id
             )
             AND from_document_entity.document_id = c.source_asset_id
             AND from_document_entity.entity_id = c.from_entity_id
            LEFT JOIN entity_document_contributions to_document_entity
              ON to_document_entity.project_id = c.project_id
             AND (
                (:tenant_id IS NULL AND to_document_entity.tenant_id IS NULL)
                OR to_document_entity.tenant_id = :tenant_id
             )
             AND to_document_entity.document_id = c.source_asset_id
             AND to_document_entity.entity_id = c.to_entity_id
            WHERE c.project_id = :project_id
              AND ((:tenant_id IS NULL AND c.tenant_id IS NULL) OR c.tenant_id = :tenant_id)
              AND c.source_asset_kind = 'document'
              AND c.status = 'active'
            """
        ),
        {
            "project_id": project_id,
            "tenant_id": tenant_id,
        },
    ).mappings().one()
    return {key: int(row[key] or 0) for key in row.keys()}


def _cross_document_same_name_merge_count(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> int:
    row = session.execute(
        text(_cross_document_same_name_merge_count_sql()),
        {"project_id": project_id, "tenant_id": tenant_id},
    ).one()
    return int(row.violation_count or 0)


def _cross_document_same_name_merge_samples(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    limit: int,
) -> list[dict[str, Any]]:
    rows = session.execute(
        text(_cross_document_same_name_merge_sql()),
        {"project_id": project_id, "tenant_id": tenant_id, "limit": max(0, limit)},
    ).mappings()
    return [
        {
            "canonical_entity_id": str(row["canonical_entity_id"]),
            "entity_type": str(row["entity_type"]),
            "normalized_name": str(row["normalized_name"]),
            "contribution_count": int(row["contribution_count"] or 0),
            "source_documents": int(row["source_documents"] or 0),
            "source_asset_ids": [str(source_id) for source_id in row["source_asset_ids"] or []],
        }
        for row in rows
    ]


def _cross_document_base_ctes() -> str:
    return """
            WITH hard_namespaces AS MATERIALIZED (
                SELECT DISTINCT
                    contract.entity_type_name,
                    hard_namespace.namespace_name
                FROM entity_resolution_contracts contract
                JOIN LATERAL jsonb_array_elements_text(
                    contract.hard_identifier_namespaces
                ) hard_namespace(namespace_name) ON true
                WHERE contract.enabled IS TRUE
                  AND (
                    contract.project_id = :project_id
                    OR contract.project_id IS NULL
                  )
                  AND (
                    (:tenant_id IS NULL AND contract.tenant_id IS NULL)
                    OR contract.tenant_id = :tenant_id
                  )
            ),
            hard_identifier_entities AS MATERIALIZED (
                SELECT DISTINCT claim.entity_id
                FROM entity_identifier_claims claim
                JOIN hard_namespaces
                  ON hard_namespaces.entity_type_name = claim.entity_type_name
                 AND hard_namespaces.namespace_name = claim.namespace_name
                WHERE claim.project_id = :project_id
                  AND (
                    (:tenant_id IS NULL AND claim.tenant_id IS NULL)
                    OR claim.tenant_id = :tenant_id
                  )
                  AND claim.entity_id IS NOT NULL
                  AND claim.revoked_at IS NULL
            ),
            violating_groups AS MATERIALIZED (
                SELECT
                    e.id AS canonical_entity_id,
                    e.entity_type,
                    lower(trim(e.canonical_name)) AS normalized_name,
                    coalesce(e.mention_count, 0)::bigint AS contribution_count,
                    cardinality(coalesce(e.source_documents, ARRAY[]::varchar[]))::bigint
                        AS source_documents,
                    coalesce(e.source_documents, ARRAY[]::varchar[])::text[]
                        AS source_document_ids
                FROM entities e
                LEFT JOIN hard_identifier_entities
                  ON hard_identifier_entities.entity_id = e.id
                WHERE e.project_id = :project_id
                  AND (
                    (:tenant_id IS NULL AND e.tenant_id IS NULL)
                    OR e.tenant_id = :tenant_id
                  )
                  AND e.archived_at IS NULL
                  AND e.source_asset_kind = 'document'
                  AND cardinality(coalesce(e.source_documents, ARRAY[]::varchar[])) > 1
                  AND hard_identifier_entities.entity_id IS NULL
            )
    """


def _cross_document_same_name_merge_count_sql() -> str:
    return (
        _cross_document_base_ctes()
        + """
            SELECT count(*)::bigint AS violation_count
            FROM violating_groups
        """
    )


def unstructured_scope_failures(validation: dict[str, Any] | None) -> list[str]:
    return _unstructured_scope_failures(validation)


def _cross_document_same_name_merge_sql() -> str:
    return (
        _cross_document_base_ctes()
        + """
            , limited_violations AS MATERIALIZED (
                SELECT *
                FROM violating_groups
                ORDER BY
                    source_documents DESC,
                    contribution_count DESC,
                    entity_type ASC,
                    normalized_name ASC
                LIMIT :limit
            )
            SELECT
                limited_violations.canonical_entity_id,
                limited_violations.entity_type,
                limited_violations.normalized_name,
                limited_violations.contribution_count,
                limited_violations.source_documents,
                source_samples.source_asset_ids
            FROM limited_violations
            LEFT JOIN LATERAL (
                SELECT array_agg(source_asset_id ORDER BY source_asset_id) AS source_asset_ids
                FROM (
                    SELECT source_document_id AS source_asset_id
                    FROM unnest(limited_violations.source_document_ids)
                        AS source_document_id
                    ORDER BY source_document_id
                    LIMIT 20
                ) sample_source_assets
            ) source_samples ON true
            ORDER BY
                source_documents DESC,
                contribution_count DESC,
                limited_violations.entity_type ASC,
                limited_violations.normalized_name ASC
        """
    )
