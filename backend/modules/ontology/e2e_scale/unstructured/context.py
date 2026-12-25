"""Aggregate source-context validation for unstructured document projections."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import bindparam, text
from sqlmodel import Session

from backend.modules.ontology.document_context_identifiers.claims import (
    _document_context_claim_specs,
)
from backend.modules.ontology.document_context_identifiers.types import (
    DocumentContextClaimSpec,
)
from backend.modules.ontology.identity_resolution.types import _NAMESPACE_ALIAS_TO_NAME

_SOURCE_PATH_VALUE_SUFFIX_RE = r"\.(txt|json|jsonl|csv|tsv|xml|html|pdf)$"


def document_source_context_identifier_coverage(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> dict[str, Any]:
    """Return aggregate coverage for source-defined document context claims."""

    rows = [
        _coverage_for_spec(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            spec=spec,
        )
        for spec in _document_context_claim_specs(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
        )
    ]
    totals = {
        "specs": len(rows),
        "document_entities_with_source_context": 0,
        "source_fact_rows": 0,
        "unique_context_matches": 0,
        "unique_context_matches_with_claims": 0,
        "missing_source_context_identifier_claims": 0,
        "ambiguous_context_matches": 0,
        "source_name_mismatch_entities": 0,
    }
    for row in rows:
        for key in totals:
            if key == "specs":
                continue
            totals[key] += int(row.get(key) or 0)
    return {
        **totals,
        "by_spec": rows,
    }


def document_source_context_identifier_failures(
    coverage: dict[str, Any] | None,
) -> list[str]:
    if not coverage:
        return []
    missing = int(coverage.get("missing_source_context_identifier_claims") or 0)
    if not missing:
        return []
    return [
        "document projection has "
        f"{missing} unique source-context identifier match(es) without claim evidence"
    ]


def document_source_context_identifier_failure_samples(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    limit: int,
) -> list[dict[str, Any]]:
    """Return bounded examples of unique source-context matches missing claims."""

    failures: list[dict[str, Any]] = []
    for spec in _document_context_claim_specs(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
    ):
        remaining = max(limit - len(failures), 0)
        if remaining <= 0:
            break
        failures.extend(
            _failure_samples_for_spec(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                spec=spec,
                limit=remaining,
            )
        )
    return failures


def _coverage_for_spec(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    spec: DocumentContextClaimSpec,
) -> dict[str, Any]:
    row = session.execute(
        _source_context_match_sql(include_samples=False),
        _spec_params(
            project_id=project_id,
            tenant_id=tenant_id,
            spec=spec,
            limit=0,
        ),
    ).mappings().one()
    return {
        **_spec_payload(spec),
        "document_entities_with_source_context": int(
            row["document_entities_with_source_context"] or 0
        ),
        "source_fact_rows": int(row["source_fact_rows"] or 0),
        "unique_context_matches": int(row["unique_context_matches"] or 0),
        "unique_context_matches_with_claims": int(
            row["unique_context_matches_with_claims"] or 0
        ),
        "missing_source_context_identifier_claims": int(
            row["missing_source_context_identifier_claims"] or 0
        ),
        "ambiguous_context_matches": int(row["ambiguous_context_matches"] or 0),
        "source_name_mismatch_entities": int(row["source_name_mismatch_entities"] or 0),
    }


def _failure_samples_for_spec(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    spec: DocumentContextClaimSpec,
    limit: int,
) -> list[dict[str, Any]]:
    rows = session.execute(
        _source_context_match_sql(include_samples=True),
        _spec_params(
            project_id=project_id,
            tenant_id=tenant_id,
            spec=spec,
            limit=limit,
        ),
    ).mappings()
    return [
        {
            **_spec_payload(spec),
            "entity_id": str(row["entity_id"]),
            "document_id": str(row["document_id"]),
            "document_source_path": row["document_source_path"],
            "canonical_name": row["canonical_name"],
            "context_value": row["context_value"],
            "expected_namespace": spec.target_namespace_name,
            "expected_identifier": row["raw_value"],
        }
        for row in rows
    ]


def _source_context_match_sql(*, include_samples: bool):
    if include_samples:
        sql = _MATCH_CTES + """
            SELECT
                entity_id,
                document_id,
                document_source_path,
                canonical_name,
                context_value,
                raw_value
            FROM unique_matches
            WHERE NOT has_claim
            ORDER BY canonical_name, entity_id
            LIMIT :limit
        """
    else:
        sql = _MATCH_CTES + """
            SELECT
                (SELECT count(*) FROM doc_context)::bigint
                    AS document_entities_with_source_context,
                (SELECT count(*) FROM source_fact_rows)::bigint AS source_fact_rows,
                count(*) FILTER (WHERE candidate_value_count = 1)::bigint
                    AS unique_context_matches,
                count(*) FILTER (
                    WHERE candidate_value_count = 1 AND has_claim
                )::bigint AS unique_context_matches_with_claims,
                count(*) FILTER (
                    WHERE candidate_value_count = 1 AND NOT has_claim
                )::bigint AS missing_source_context_identifier_claims,
                count(*) FILTER (WHERE candidate_value_count > 1)::bigint
                    AS ambiguous_context_matches,
                count(*) FILTER (
                    WHERE candidate_value_count IS NULL AND has_context_candidates
                )::bigint AS source_name_mismatch_entities
            FROM matches
        """
    return text(sql).bindparams(bindparam("context_aliases", expanding=True))


_MATCH_CTES = """
WITH document_tokens AS (
    SELECT
        e.id AS entity_id,
        e.canonical_name,
        d.id AS document_id,
        d.source_path AS document_source_path,
        regexp_split_to_array(coalesce(d.source_path, ''), '[/:]') AS tokens
    FROM entities e
    JOIN documents d
      ON d.id = e.source_asset_id
     AND d.project_id = e.project_id
     AND ((:tenant_id IS NULL AND d.tenant_id IS NULL) OR d.tenant_id = :tenant_id)
    WHERE e.project_id = :project_id
      AND ((:tenant_id IS NULL AND e.tenant_id IS NULL) OR e.tenant_id = :tenant_id)
      AND e.archived_at IS NULL
      AND e.entity_type = :target_entity_type
      AND e.source_asset_kind = 'document'
),
document_context_values AS (
    SELECT DISTINCT
        tokened.entity_id,
        tokened.canonical_name,
        tokened.document_id,
        tokened.document_source_path,
        regexp_replace(
            tokened.tokens[token_index + 1],
            :source_path_value_suffix_re,
            '',
            'i'
        ) AS context_value
    FROM document_tokens tokened
    CROSS JOIN LATERAL generate_subscripts(tokened.tokens, 1) AS token_index
    WHERE token_index < array_length(tokened.tokens, 1)
      AND lower(tokened.tokens[token_index]) IN :context_aliases
),
doc_context AS (
    SELECT
        entity_id,
        max(canonical_name) AS canonical_name,
        max(document_id::text)::uuid AS document_id,
        max(document_source_path) AS document_source_path,
        min(context_value) AS context_value
    FROM document_context_values
    WHERE nullif(context_value, '') IS NOT NULL
    GROUP BY entity_id
    HAVING count(DISTINCT context_value) = 1
),
source_fact_rows AS (
    SELECT
        contribution.id,
        COALESCE(
            contribution.identity_values ->> :context_column,
            contribution.source_columns ->> :context_column
        ) AS context_value,
        COALESCE(
            contribution.identity_values ->> :target_id_column,
            contribution.source_columns ->> :target_id_column
        ) AS raw_value,
        COALESCE(
            contribution.source_columns ->> :target_name_column,
            contribution.identity_values ->> :target_name_column
        ) AS matched_name
    FROM entity_tabular_contributions contribution
    JOIN doc_context doc
      ON doc.context_value = COALESCE(
            contribution.identity_values ->> :context_column,
            contribution.source_columns ->> :context_column
         )
    WHERE contribution.mapping_id = :fact_mapping_id
      AND contribution.project_id = :project_id
      AND ((:tenant_id IS NULL AND contribution.tenant_id IS NULL)
           OR contribution.tenant_id = :tenant_id)
),
candidate_groups AS (
    SELECT
        context_value,
        nullif(lower(regexp_replace(trim(matched_name), '\\s+', ' ', 'g')), '')
            AS normalized_name,
        count(DISTINCT nullif(raw_value, ''))::bigint AS candidate_value_count,
        min(nullif(raw_value, '')) AS raw_value
    FROM source_fact_rows
    WHERE nullif(raw_value, '') IS NOT NULL
      AND nullif(matched_name, '') IS NOT NULL
    GROUP BY context_value, normalized_name
),
context_candidate_values AS (
    SELECT DISTINCT context_value
    FROM source_fact_rows
),
matches AS (
    SELECT
        doc.entity_id,
        doc.canonical_name,
        doc.document_id,
        doc.document_source_path,
        doc.context_value,
        candidates.candidate_value_count,
        candidates.raw_value,
        context_candidate.context_value IS NOT NULL AS has_context_candidates,
        EXISTS (
            SELECT 1
            FROM entity_identifier_claims claim
            WHERE claim.project_id = :project_id
              AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL)
                   OR claim.tenant_id = :tenant_id)
              AND claim.entity_id = doc.entity_id
              AND claim.revoked_at IS NULL
              AND claim.namespace_name = :target_namespace_name
              AND (
                    claim.normalized_value = candidates.raw_value
                    OR claim.raw_value = candidates.raw_value
              )
        ) AS has_claim
    FROM doc_context doc
    LEFT JOIN candidate_groups candidates
      ON candidates.context_value = doc.context_value
     AND candidates.normalized_name = nullif(
            lower(regexp_replace(trim(doc.canonical_name), '\\s+', ' ', 'g')),
            ''
         )
    LEFT JOIN context_candidate_values context_candidate
      ON context_candidate.context_value = doc.context_value
),
unique_matches AS (
    SELECT *
    FROM matches
    WHERE candidate_value_count = 1
)
"""


def _spec_params(
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    spec: DocumentContextClaimSpec,
    limit: int,
) -> dict[str, Any]:
    return {
        "project_id": project_id,
        "tenant_id": tenant_id,
        "fact_mapping_id": spec.fact_mapping_id,
        "context_aliases": _context_aliases(spec.context_namespace_name),
        "context_column": spec.context_column,
        "target_entity_type": spec.target_entity_type,
        "target_namespace_name": spec.target_namespace_name,
        "target_id_column": spec.target_id_column,
        "target_name_column": spec.target_name_column,
        "source_path_value_suffix_re": _SOURCE_PATH_VALUE_SUFFIX_RE,
        "limit": limit,
    }


def _context_aliases(namespace_name: str) -> list[str]:
    aliases = [
        alias
        for alias, target_namespace in _NAMESPACE_ALIAS_TO_NAME.items()
        if target_namespace == namespace_name
    ]
    return sorted({namespace_name, *aliases})


def _spec_payload(spec: DocumentContextClaimSpec) -> dict[str, Any]:
    return {
        "fact_mapping_id": str(spec.fact_mapping_id),
        "context_entity_type": spec.context_entity_type,
        "context_namespace_name": spec.context_namespace_name,
        "context_column": spec.context_column,
        "target_entity_type": spec.target_entity_type,
        "target_namespace_name": spec.target_namespace_name,
        "target_id_column": spec.target_id_column,
        "target_name_column": spec.target_name_column,
    }
