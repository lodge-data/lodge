"""Identifier-claim coverage checks for document ontology projections."""

from __future__ import annotations

import json
import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.modules.ontology.identity_resolution.types import _NAMESPACE_ALIAS_TO_NAME


def document_hard_identifier_claim_coverage(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> dict[str, Any]:
    """Count document contribution identifiers that did not reach claim evidence."""

    row = session.execute(
        text(
            """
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
            namespace_property_aliases AS MATERIALIZED (
                SELECT DISTINCT
                    hard_namespaces.namespace_name,
                    alias.alias_name
                FROM hard_namespaces
                JOIN LATERAL jsonb_each_text(
                    CAST(:namespace_aliases AS jsonb)
                ) AS alias(alias_name, namespace_name)
                  ON alias.namespace_name = hard_namespaces.namespace_name
                UNION
                SELECT
                    namespace_name,
                    namespace_name AS alias_name
                FROM hard_namespaces
            ),
            expected_claims AS MATERIALIZED (
                SELECT DISTINCT
                    c.id AS contribution_id,
                    c.canonical_entity_id,
                    c.entity_type,
                    hard_namespaces.namespace_name,
                    NULLIF(trim(c.entity_properties ->> aliases.alias_name), '')
                        AS raw_value
                FROM ontology_entity_contributions c
                JOIN hard_namespaces
                  ON hard_namespaces.entity_type_name IN (c.entity_type, '*')
                JOIN namespace_property_aliases aliases
                  ON aliases.namespace_name = hard_namespaces.namespace_name
                WHERE c.project_id = :project_id
                  AND (
                    (:tenant_id IS NULL AND c.tenant_id IS NULL)
                    OR c.tenant_id = :tenant_id
                  )
                  AND c.source_asset_kind = 'document'
                  AND c.status = 'projected'
                  AND c.canonical_entity_id IS NOT NULL
                  AND c.entity_properties ? aliases.alias_name
            ),
            contribution_claims AS MATERIALIZED (
                SELECT DISTINCT
                    claim.ontology_entity_contribution_id AS contribution_id,
                    claim.entity_id,
                    claim.entity_type_name,
                    claim.namespace_name,
                    claim.raw_value,
                    claim.normalized_value
                FROM entity_identifier_claims claim
                WHERE claim.project_id = :project_id
                  AND (
                    (:tenant_id IS NULL AND claim.tenant_id IS NULL)
                    OR claim.tenant_id = :tenant_id
                  )
                  AND claim.revoked_at IS NULL
                  AND claim.ontology_entity_contribution_id IS NOT NULL
            ),
            entity_claims AS MATERIALIZED (
                SELECT DISTINCT
                    claim.entity_id,
                    claim.entity_type_name,
                    claim.namespace_name,
                    claim.raw_value,
                    claim.normalized_value
                FROM entity_identifier_claims claim
                WHERE claim.project_id = :project_id
                  AND (
                    (:tenant_id IS NULL AND claim.tenant_id IS NULL)
                    OR claim.tenant_id = :tenant_id
                  )
                  AND claim.revoked_at IS NULL
            )
            SELECT
                count(*) FILTER (WHERE expected.raw_value IS NOT NULL)::bigint
                    AS expected_hard_identifier_claims,
                count(*) FILTER (
                    WHERE expected.raw_value IS NOT NULL
                      AND contribution_claim.contribution_id IS NOT NULL
                )::bigint AS linked_hard_identifier_claims,
                count(*) FILTER (
                    WHERE expected.raw_value IS NOT NULL
                      AND contribution_claim.contribution_id IS NULL
                      AND entity_claim.entity_id IS NOT NULL
                )::bigint AS entity_level_hard_identifier_claims,
                count(*) FILTER (
                    WHERE expected.raw_value IS NOT NULL
                      AND contribution_claim.contribution_id IS NULL
                )::bigint AS missing_linked_hard_identifier_claims
            FROM expected_claims expected
            LEFT JOIN contribution_claims contribution_claim
              ON contribution_claim.contribution_id = expected.contribution_id
             AND contribution_claim.entity_id = expected.canonical_entity_id
             AND contribution_claim.entity_type_name = expected.entity_type
             AND contribution_claim.namespace_name = expected.namespace_name
             AND (
                contribution_claim.raw_value = expected.raw_value
                OR contribution_claim.normalized_value = expected.raw_value
             )
            LEFT JOIN entity_claims entity_claim
              ON entity_claim.entity_id = expected.canonical_entity_id
             AND entity_claim.entity_type_name = expected.entity_type
             AND entity_claim.namespace_name = expected.namespace_name
             AND (
                entity_claim.raw_value = expected.raw_value
                OR entity_claim.normalized_value = expected.raw_value
             )
            """
        ),
        {
            "project_id": project_id,
            "tenant_id": tenant_id,
            "namespace_aliases": json.dumps(_NAMESPACE_ALIAS_TO_NAME),
        },
    ).mappings().one()
    return {key: int(row[key] or 0) for key in row.keys()}


def document_hard_identifier_claim_failures(coverage: dict[str, Any] | None) -> list[str]:
    if not coverage:
        return []
    missing = int(coverage.get("missing_linked_hard_identifier_claims") or 0)
    if not missing:
        return []
    return [
        "document projection has "
        f"{missing} hard identifier value(s) without contribution-linked claim evidence"
    ]


__all__ = [
    "document_hard_identifier_claim_coverage",
    "document_hard_identifier_claim_failures",
]
