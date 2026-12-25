"""Document entity contribution integrity checks for ontology scale harnesses."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

_UUID_RE = (
    "^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-"
    "[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$"
)


def document_entity_integrity(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> dict[str, Any]:
    row = session.execute(
        text(
            """
            WITH document_contributions AS MATERIALIZED (
                SELECT
                    c.id,
                    c.tenant_id,
                    c.project_id,
                    c.source_asset_kind,
                    c.source_asset_id,
                    c.source_locator,
                    c.evidence_locator,
                    c.canonical_entity_id,
                    c.projector_id,
                    c.write_scope,
                    c.status,
                    coalesce(
                        c.evidence_locator ->> 'chunk_id',
                        c.source_locator ->> 'chunk_id'
                    ) AS evidence_chunk_id_text
                FROM ontology_entity_contributions c
                WHERE c.project_id = :project_id
                  AND (
                    (:tenant_id IS NULL AND c.tenant_id IS NULL)
                    OR c.tenant_id = :tenant_id
                  )
                  AND c.source_asset_kind = 'document'
            ),
            scoped_contributions AS MATERIALIZED (
                SELECT
                    document_contributions.*,
                    CASE
                      WHEN evidence_chunk_id_text ~ :uuid_pattern
                      THEN evidence_chunk_id_text::uuid
                      ELSE NULL::uuid
                    END AS evidence_chunk_id
                FROM document_contributions
            )
            SELECT
                count(c.id)::bigint AS document_entity_contributions,
                count(DISTINCT c.source_asset_id)::bigint AS source_documents,
                count(DISTINCT c.canonical_entity_id) FILTER (
                    WHERE c.canonical_entity_id IS NOT NULL
                )::bigint AS canonical_entities,
                count(c.id) FILTER (
                    WHERE c.status != 'projected' OR c.canonical_entity_id IS NULL
                )::bigint AS document_entity_unprojected_contributions,
                count(c.id) FILTER (
                    WHERE c.canonical_entity_id IS NOT NULL AND e.id IS NULL
                )::bigint AS document_entity_missing_entities,
                count(c.id) FILTER (
                    WHERE c.source_locator IS NULL
                       OR c.source_locator IN ('{}'::jsonb, 'null'::jsonb)
                )::bigint AS document_entity_missing_source_locators,
                count(c.id) FILTER (
                    WHERE c.evidence_locator IS NULL
                       OR c.evidence_locator IN ('{}'::jsonb, 'null'::jsonb)
                )::bigint AS document_entity_missing_evidence_locators,
                count(c.id) FILTER (WHERE d.id IS NULL)::bigint
                    AS document_entity_missing_source_documents,
                count(c.id) FILTER (WHERE evidence_chunk.id IS NULL)::bigint
                    AS document_entity_missing_evidence_chunks,
                count(c.id) FILTER (
                    WHERE c.canonical_entity_id IS NOT NULL
                      AND edc.id IS NULL
                )::bigint AS document_entity_document_contribution_mismatches,
                count(c.id) FILTER (
                    WHERE c.canonical_entity_id IS NOT NULL
                      AND edc.id IS NOT NULL
                      AND (
                        edc.source_asset_kind IS DISTINCT FROM c.source_asset_kind
                        OR edc.source_asset_id IS DISTINCT FROM c.source_asset_id
                        OR coalesce(edc.source_locator, '{}'::jsonb)
                           IS DISTINCT FROM coalesce(c.source_locator, '{}'::jsonb)
                        OR edc.projector_id IS DISTINCT FROM c.projector_id
                        OR edc.write_scope IS DISTINCT FROM c.write_scope
                      )
                )::bigint AS document_entity_attribution_source_mismatches,
                count(c.id) FILTER (
                    WHERE e.id IS NOT NULL
                      AND NOT c.source_asset_id::text = ANY(
                        coalesce(e.source_documents, ARRAY[]::varchar[])
                      )
                )::bigint AS document_entity_read_model_source_mismatches
            FROM scoped_contributions c
            LEFT JOIN entities e
              ON e.id = c.canonical_entity_id
             AND e.project_id = c.project_id
             AND ((:tenant_id IS NULL AND e.tenant_id IS NULL) OR e.tenant_id = :tenant_id)
             AND e.archived_at IS NULL
            LEFT JOIN documents d
              ON d.id = c.source_asset_id
             AND d.project_id = c.project_id
             AND ((:tenant_id IS NULL AND d.tenant_id IS NULL) OR d.tenant_id = :tenant_id)
            LEFT JOIN document_chunks evidence_chunk
              ON evidence_chunk.document_id = c.source_asset_id
             AND evidence_chunk.id = c.evidence_chunk_id
            LEFT JOIN entity_document_contributions edc
              ON edc.project_id = c.project_id
             AND ((:tenant_id IS NULL AND edc.tenant_id IS NULL) OR edc.tenant_id = :tenant_id)
             AND edc.document_id = c.source_asset_id
             AND edc.entity_id = c.canonical_entity_id
            """
        ),
        {"project_id": project_id, "tenant_id": tenant_id, "uuid_pattern": _UUID_RE},
    ).mappings().one()
    return {key: int(row[key] or 0) for key in row.keys()}


def document_entity_integrity_failures(validation: dict[str, Any]) -> list[str]:
    failures: list[str] = []
    for key, label in (
        (
            "document_entity_unprojected_contributions",
            "unprojected document entity contribution",
        ),
        ("document_entity_missing_entities", "document entity contribution missing entity"),
        (
            "document_entity_missing_source_locators",
            "document entity contribution missing source locator",
        ),
        (
            "document_entity_missing_evidence_locators",
            "document entity contribution missing evidence locator",
        ),
        (
            "document_entity_missing_source_documents",
            "document entity contribution missing source document",
        ),
        (
            "document_entity_missing_evidence_chunks",
            "document entity contribution missing evidence chunk",
        ),
        (
            "document_entity_document_contribution_mismatches",
            "document entity contribution missing document attribution",
        ),
        (
            "document_entity_attribution_source_mismatches",
            "document entity attribution source mismatch",
        ),
        (
            "document_entity_read_model_source_mismatches",
            "document entity read-model source mismatch",
        ),
    ):
        count = int(validation.get(key) or 0)
        if count:
            failures.append(f"document projection has {count} {label}(s)")
    return failures


__all__ = [
    "document_entity_integrity",
    "document_entity_integrity_failures",
]
