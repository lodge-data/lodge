"""Set-based readiness metrics for document authority identifier repair."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import IDENTIFIER_CLAIM_VALID
from backend.modules.assets import AssetKind
from backend.modules.ontology.identity_resolution.person_types import (
    is_person_like_entity_type,
)


def document_authority_readiness_for_project(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    namespaces: list[str],
) -> dict[str, Any]:
    """Return exact readiness counts for all missing document entities."""

    if not entity_type_name or not namespaces:
        return local_authority_readiness_for_groups(
            [],
            entity_type_name=entity_type_name,
        )
    row = session.execute(
        text(
            """
            WITH missing_entities AS (
                SELECT
                    e.id,
                    coalesce(
                        nullif(
                            lower(regexp_replace(trim(e.canonical_name), '\\s+', ' ', 'g')),
                            ''
                        ),
                        ''
                    ) AS normalized_name
                FROM entities e
                JOIN documents d ON d.id = e.source_asset_id
                    AND d.project_id = e.project_id
                    AND ((:tenant_id IS NULL AND d.tenant_id IS NULL)
                         OR d.tenant_id = :tenant_id)
                WHERE e.project_id = :project_id
                  AND ((:tenant_id IS NULL AND e.tenant_id IS NULL)
                       OR e.tenant_id = :tenant_id)
                  AND e.archived_at IS NULL
                  AND e.entity_type = :entity_type
                  AND e.source_asset_kind = :document_kind
                  AND NOT EXISTS (
                      SELECT 1
                      FROM entity_identifier_claims claim
                      WHERE claim.project_id = e.project_id
                        AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL)
                             OR claim.tenant_id = :tenant_id)
                        AND claim.entity_id = e.id
                        AND claim.revoked_at IS NULL
                        AND claim.namespace_name = ANY(:namespaces)
                  )
            ),
            missing_groups AS (
                SELECT normalized_name, count(*)::bigint AS entity_count
                FROM missing_entities
                GROUP BY normalized_name
            ),
            authority_entities AS (
                SELECT DISTINCT
                    e.id,
                    coalesce(
                        nullif(
                            lower(regexp_replace(trim(e.canonical_name), '\\s+', ' ', 'g')),
                            ''
                        ),
                        ''
                    ) AS normalized_name
                FROM entities e
                JOIN entity_identifier_claims claim
                  ON claim.project_id = e.project_id
                 AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL)
                      OR claim.tenant_id = :tenant_id)
                 AND claim.entity_id = e.id
                 AND claim.revoked_at IS NULL
                 AND claim.namespace_name = ANY(:namespaces)
                 AND claim.validation_status = :valid_status
                WHERE e.project_id = :project_id
                  AND ((:tenant_id IS NULL AND e.tenant_id IS NULL)
                       OR e.tenant_id = :tenant_id)
                  AND e.archived_at IS NULL
                  AND e.entity_type = :entity_type
            ),
            authority_counts AS (
                SELECT normalized_name, count(*)::bigint AS candidate_count
                FROM authority_entities
                GROUP BY normalized_name
            )
            SELECT
                count(*)::bigint AS total_groups,
                coalesce(sum(missing.entity_count), 0)::bigint AS total_entities,
                count(*) FILTER (
                    WHERE coalesce(authority.candidate_count, 0) = 0
                )::bigint AS groups_without_candidates,
                coalesce(sum(missing.entity_count) FILTER (
                    WHERE coalesce(authority.candidate_count, 0) = 0
                ), 0)::bigint AS entities_without_candidates,
                count(*) FILTER (
                    WHERE coalesce(authority.candidate_count, 0) > 0
                )::bigint AS groups_with_candidates,
                coalesce(sum(missing.entity_count) FILTER (
                    WHERE coalesce(authority.candidate_count, 0) > 0
                ), 0)::bigint AS entities_with_candidates,
                count(*) FILTER (
                    WHERE coalesce(authority.candidate_count, 0) = 1
                )::bigint AS single_candidate_groups,
                coalesce(sum(missing.entity_count) FILTER (
                    WHERE coalesce(authority.candidate_count, 0) = 1
                ), 0)::bigint AS single_candidate_entities,
                count(*) FILTER (
                    WHERE coalesce(authority.candidate_count, 0) > 1
                )::bigint AS ambiguous_candidate_groups,
                coalesce(sum(missing.entity_count) FILTER (
                    WHERE coalesce(authority.candidate_count, 0) > 1
                ), 0)::bigint AS ambiguous_candidate_entities
            FROM missing_groups missing
            LEFT JOIN authority_counts authority
              ON authority.normalized_name = missing.normalized_name
            """
        ),
        {
            "project_id": project_id,
            "tenant_id": tenant_id,
            "entity_type": entity_type_name,
            "document_kind": AssetKind.DOCUMENT.value,
            "namespaces": namespaces,
            "valid_status": IDENTIFIER_CLAIM_VALID,
        },
    ).one()
    return _readiness_from_counts(
        entity_type_name=entity_type_name,
        groups_without_candidates=int(row.groups_without_candidates or 0),
        entities_without_candidates=int(row.entities_without_candidates or 0),
        groups_with_candidates=int(row.groups_with_candidates or 0),
        entities_with_candidates=int(row.entities_with_candidates or 0),
        single_candidate_groups=int(row.single_candidate_groups or 0),
        single_candidate_entities=int(row.single_candidate_entities or 0),
        ambiguous_candidate_groups=int(row.ambiguous_candidate_groups or 0),
        ambiguous_candidate_entities=int(row.ambiguous_candidate_entities or 0),
    )


def local_authority_readiness_for_groups(
    groups: list[dict[str, Any]],
    *,
    entity_type_name: str,
) -> dict[str, Any]:
    groups_with_candidates = 0
    entities_with_candidates = 0
    single_candidate_groups = 0
    single_candidate_entities = 0
    ambiguous_candidate_groups = 0
    ambiguous_candidate_entities = 0
    no_candidate_groups = 0
    no_candidate_entities = 0
    for group in groups:
        candidate_count = int(group.get("local_authority_candidate_count") or 0)
        entity_count = int(group.get("sample_entity_count") or 0)
        if candidate_count == 0:
            no_candidate_groups += 1
            no_candidate_entities += entity_count
            continue
        groups_with_candidates += 1
        entities_with_candidates += entity_count
        if candidate_count == 1:
            single_candidate_groups += 1
            single_candidate_entities += entity_count
        else:
            ambiguous_candidate_groups += 1
            ambiguous_candidate_entities += entity_count
    return _readiness_from_counts(
        entity_type_name=entity_type_name,
        groups_without_candidates=no_candidate_groups,
        entities_without_candidates=no_candidate_entities,
        groups_with_candidates=groups_with_candidates,
        entities_with_candidates=entities_with_candidates,
        single_candidate_groups=single_candidate_groups,
        single_candidate_entities=single_candidate_entities,
        ambiguous_candidate_groups=ambiguous_candidate_groups,
        ambiguous_candidate_entities=ambiguous_candidate_entities,
    )


def _readiness_from_counts(
    *,
    entity_type_name: str,
    groups_without_candidates: int,
    entities_without_candidates: int,
    groups_with_candidates: int,
    entities_with_candidates: int,
    single_candidate_groups: int,
    single_candidate_entities: int,
    ambiguous_candidate_groups: int,
    ambiguous_candidate_entities: int,
) -> dict[str, Any]:
    person_like = is_person_like_entity_type(entity_type_name)
    blocked_entities = single_candidate_entities if person_like else 0
    blocked_groups = single_candidate_groups if person_like else 0
    return {
        "person_like_entity_type": person_like,
        "groups_without_local_authority_candidates": groups_without_candidates,
        "entities_without_local_authority_candidates": entities_without_candidates,
        "groups_with_local_authority_candidates": groups_with_candidates,
        "entities_with_local_authority_candidates": entities_with_candidates,
        "single_local_authority_candidate_groups": single_candidate_groups,
        "single_local_authority_candidate_entities": single_candidate_entities,
        "ambiguous_local_authority_candidate_groups": ambiguous_candidate_groups,
        "ambiguous_local_authority_candidate_entities": ambiguous_candidate_entities,
        "policy_eligible_single_candidate_groups": (
            0 if person_like else single_candidate_groups
        ),
        "policy_eligible_single_candidate_entities": (
            0 if person_like else single_candidate_entities
        ),
        "policy_blocked_single_candidate_groups": blocked_groups,
        "policy_blocked_single_candidate_entities": blocked_entities,
        "policy_blocked_reason": (
            "person_like_entity_type" if person_like and single_candidate_groups else None
        ),
    }


__all__ = [
    "document_authority_readiness_for_project",
    "local_authority_readiness_for_groups",
]
