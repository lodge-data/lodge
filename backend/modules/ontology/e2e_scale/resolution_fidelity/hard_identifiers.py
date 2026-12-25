"""Hard-identifier cluster fidelity aggregation for the resolution fidelity gate."""

from __future__ import annotations

from typing import Any

from sqlalchemy import text
from sqlmodel import Session


def _hard_identifier_row(session: Session) -> Any:
    return session.execute(
        text(
            """
            WITH
            hard_value_groups AS (
                SELECT
                    entity_type_name,
                    namespace_name,
                    normalized_value,
                    count(DISTINCT entity_id)::bigint AS entity_count,
                    count(DISTINCT canonical_id)::bigint AS canonical_count
                FROM ontology_e2e_resolution_fidelity_claims
                GROUP BY entity_type_name, namespace_name, normalized_value
            ),
            split_candidates AS (
                SELECT group_row.*
                FROM hard_value_groups group_row
                WHERE group_row.canonical_count > 1
            ),
            allowed_conflict_groups AS (
                SELECT DISTINCT
                    candidate.entity_type_name,
                    candidate.namespace_name,
                    candidate.normalized_value
                FROM split_candidates candidate
                JOIN ontology_e2e_resolution_fidelity_claims member_claim
                  ON member_claim.entity_type_name = candidate.entity_type_name
                 AND member_claim.namespace_name = candidate.namespace_name
                 AND member_claim.normalized_value = candidate.normalized_value
                JOIN ontology_e2e_resolution_fidelity_claims sibling
                  ON sibling.entity_type_name = candidate.entity_type_name
                 AND sibling.entity_id = member_claim.entity_id
                 AND sibling.namespace_name <> candidate.namespace_name
                GROUP BY
                    candidate.entity_type_name,
                    candidate.namespace_name,
                    candidate.normalized_value,
                    sibling.namespace_name
                HAVING count(DISTINCT sibling.normalized_value) > 1
            ),
            split_groups AS (
                SELECT candidate.*
                FROM split_candidates candidate
                LEFT JOIN allowed_conflict_groups allowed
                  ON allowed.entity_type_name = candidate.entity_type_name
                 AND allowed.namespace_name = candidate.namespace_name
                 AND allowed.normalized_value = candidate.normalized_value
                WHERE allowed.entity_type_name IS NULL
            ),
            canonical_conflicts AS (
                SELECT
                    entity_type_name,
                    canonical_id,
                    namespace_name,
                    count(DISTINCT normalized_value)::bigint AS distinct_value_count,
                    count(DISTINCT entity_id)::bigint AS entity_count
                FROM ontology_e2e_resolution_fidelity_claims
                GROUP BY entity_type_name, canonical_id, namespace_name
                HAVING count(DISTINCT normalized_value) > 1
            ),
            contract_count AS (
                SELECT count(DISTINCT entity_type_name)::bigint AS value
                FROM ontology_e2e_resolution_fidelity_claims
            ),
            claim_count AS (
                SELECT count(*)::bigint AS value
                FROM ontology_e2e_resolution_fidelity_claims
            )
            SELECT
                (SELECT value FROM contract_count) AS hard_identifier_contracts,
                (SELECT value FROM claim_count) AS hard_identifier_claims,
                (SELECT count(*)::bigint FROM hard_value_groups) AS hard_identifier_groups,
                (SELECT count(*)::bigint FROM split_groups) AS split_hard_identifier_groups,
                (
                    SELECT COALESCE(jsonb_agg(to_jsonb(sample_row)), '[]'::jsonb)
                    FROM (
                        SELECT
                            entity_type_name,
                            namespace_name,
                            normalized_value,
                            entity_count,
                            canonical_count
                        FROM split_groups
                        ORDER BY entity_type_name, namespace_name, normalized_value
                        LIMIT 10
                    ) sample_row
                ) AS split_hard_identifier_group_samples,
                (
                    SELECT count(*)::bigint
                    FROM canonical_conflicts
                ) AS canonical_hard_identifier_conflicts,
                (
                    SELECT COALESCE(jsonb_agg(to_jsonb(sample_row)), '[]'::jsonb)
                    FROM (
                        SELECT
                            entity_type_name,
                            canonical_id::text AS canonical_id,
                            namespace_name,
                            distinct_value_count,
                            entity_count
                        FROM canonical_conflicts
                        ORDER BY entity_type_name, namespace_name, canonical_id
                        LIMIT 10
                    ) sample_row
                ) AS canonical_hard_identifier_conflict_samples
            """
        ),
    ).one()


__all__ = ["_hard_identifier_row"]
