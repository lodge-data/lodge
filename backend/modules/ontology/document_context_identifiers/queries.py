"""SQL helpers for document-context identifier claim backfills."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.assets import AssetKind
from backend.modules.ontology.document_context_identifiers.types import (
    DocumentContextClaimSpec,
)
from backend.modules.ontology.identity_resolution.claims.claims import (
    extract_identifier_claims_from_source_path,
)

_NAME_KEY_TRANSLATION = str.maketrans(
    "\u2010\u2011\u2012\u2013\u2014\u2212\u2018\u2019\u201b\u2032\uff07",
    "------'''''",
)


def document_entities_with_work_context(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    context_entity_type_name: str,
    context_namespace_name: str,
    entity_type_name: str,
    namespace_name: str,
) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            """
            SELECT
                e.id AS entity_id,
                e.canonical_name,
                d.id AS document_id,
                d.source_path AS document_source_path
            FROM entities e
            JOIN documents d ON d.id = e.source_asset_id
                AND d.project_id = e.project_id
                AND ((:tenant_id IS NULL AND d.tenant_id IS NULL) OR d.tenant_id = :tenant_id)
            WHERE e.project_id = :project_id
              AND ((:tenant_id IS NULL AND e.tenant_id IS NULL) OR e.tenant_id = :tenant_id)
              AND e.archived_at IS NULL
              AND e.entity_type = :entity_type
              AND e.source_asset_kind = :document_kind
              AND NOT EXISTS (
                  SELECT 1
                  FROM entity_identifier_claims claim
                  WHERE claim.project_id = :project_id
                    AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL)
                         OR claim.tenant_id = :tenant_id)
                    AND claim.entity_id = e.id
                    AND claim.entity_type_name = :entity_type
                    AND claim.revoked_at IS NULL
                    AND claim.namespace_name = :namespace_name
              )
            """
        ),
        {
            "project_id": project_id,
            "tenant_id": tenant_id,
            "entity_type": entity_type_name,
            "document_kind": AssetKind.DOCUMENT.value,
            "namespace_name": namespace_name,
        },
    ).mappings()
    entities: list[dict[str, Any]] = []
    for row in rows:
        work_claims = extract_identifier_claims_from_source_path(
            entity_type_name=context_entity_type_name,
            source_path=row["document_source_path"],
        )
        work_ids = [
            claim.normalized_value
            for claim in work_claims
            if claim.namespace_name == context_namespace_name
        ]
        if len(set(work_ids)) != 1:
            continue
        entities.append({**dict(row), "work_id": work_ids[0]})
    return entities


def fact_candidates_for_work_ids(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    spec: DocumentContextClaimSpec,
    work_ids: list[str],
) -> list[dict[str, Any]]:
    if not work_ids:
        return []
    rows = session.execute(
        text(
            """
            SELECT
                contribution.id AS fact_contribution_id,
                contribution.row_key AS fact_row_key,
                contribution.identity_values AS fact_identity_values,
                contribution.source_transaction_id,
                contribution.source_materialization_id,
                contribution.projection_run_id,
                contribution.identity_values ->> :context_column AS work_id,
                COALESCE(
                    contribution.identity_values ->> :target_id_column,
                    contribution.source_columns ->> :target_id_column
                ) AS raw_value,
                COALESCE(
                    contribution.source_columns ->> :target_name_column,
                    contribution.identity_values ->> :target_name_column
                ) AS matched_name
            FROM entity_tabular_contributions contribution
            WHERE contribution.mapping_id = :mapping_id
              AND ((:tenant_id IS NULL AND contribution.tenant_id IS NULL)
                   OR contribution.tenant_id = :tenant_id)
              AND contribution.identity_values ->> :context_column = ANY(:work_ids)
              AND NULLIF(
                    COALESCE(
                        contribution.identity_values ->> :target_id_column,
                        contribution.source_columns ->> :target_id_column
                    ),
                    ''
                  ) IS NOT NULL
              AND NULLIF(
                    COALESCE(
                        contribution.source_columns ->> :target_name_column,
                        contribution.identity_values ->> :target_name_column
                    ),
                    ''
                  ) IS NOT NULL
            """
        ),
        {
            "mapping_id": spec.fact_mapping_id,
            "tenant_id": tenant_id,
            "context_column": spec.context_column,
            "target_id_column": spec.target_id_column,
            "target_name_column": spec.target_name_column,
            "work_ids": work_ids,
        },
    ).mappings()
    return [dict(row) for row in rows]


def fact_candidate_health_for_work_ids(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    spec: DocumentContextClaimSpec,
    work_ids: list[str],
) -> dict[str, int]:
    if not work_ids:
        return {
            "source_fact_rows": 0,
            "rows_with_target_id": 0,
            "rows_with_target_name": 0,
            "candidate_rows_with_id_and_name": 0,
        }
    row = session.execute(
        text(
            """
            SELECT
                count(*)::bigint AS source_fact_rows,
                count(*) FILTER (
                    WHERE NULLIF(
                        COALESCE(
                            contribution.identity_values ->> :target_id_column,
                            contribution.source_columns ->> :target_id_column
                        ),
                        ''
                    ) IS NOT NULL
                )::bigint AS rows_with_target_id,
                count(*) FILTER (
                    WHERE NULLIF(
                        COALESCE(
                            contribution.source_columns ->> :target_name_column,
                            contribution.identity_values ->> :target_name_column
                        ),
                        ''
                    ) IS NOT NULL
                )::bigint AS rows_with_target_name,
                count(*) FILTER (
                    WHERE NULLIF(
                        COALESCE(
                            contribution.identity_values ->> :target_id_column,
                            contribution.source_columns ->> :target_id_column
                        ),
                        ''
                    ) IS NOT NULL
                      AND NULLIF(
                        COALESCE(
                            contribution.source_columns ->> :target_name_column,
                            contribution.identity_values ->> :target_name_column
                        ),
                        ''
                    ) IS NOT NULL
                )::bigint AS candidate_rows_with_id_and_name
            FROM entity_tabular_contributions contribution
            WHERE contribution.mapping_id = :mapping_id
              AND ((:tenant_id IS NULL AND contribution.tenant_id IS NULL)
                   OR contribution.tenant_id = :tenant_id)
              AND contribution.identity_values ->> :context_column = ANY(:work_ids)
            """
        ),
        {
            "mapping_id": spec.fact_mapping_id,
            "tenant_id": tenant_id,
            "context_column": spec.context_column,
            "target_id_column": spec.target_id_column,
            "target_name_column": spec.target_name_column,
            "work_ids": work_ids,
        },
    ).one()
    return {
        "source_fact_rows": int(row.source_fact_rows or 0),
        "rows_with_target_id": int(row.rows_with_target_id or 0),
        "rows_with_target_name": int(row.rows_with_target_name or 0),
        "candidate_rows_with_id_and_name": int(row.candidate_rows_with_id_and_name or 0),
    }


def name_key(value: Any) -> str:
    normalized = str(value or "").casefold()
    normalized = normalized.translate(_NAME_KEY_TRANSLATION)
    return " ".join(normalized.split())
