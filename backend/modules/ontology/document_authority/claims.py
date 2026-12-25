"""Contract-gated identifier-claim backfill from local authority entities."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import (
    IDENTIFIER_CLAIM_VALID,
    RESOLUTION_STRATEGY_DISABLED,
)
from backend.modules.assets import AssetKind
from backend.modules.ontology.document_authority.claims_payloads import (
    proposal_sample,
    result_payload,
    skipped_payload,
)
from backend.modules.ontology.identity_resolution.common import _active_contract
from backend.modules.ontology.identity_resolution.person_types import (
    is_person_like_entity_type,
)
from backend.modules.ontology.identity_resolution.types import (
    _normalize_key,
    entity_unique_identifier_namespaces,
)


def backfill_document_authority_identifier_claims_for_project(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    limit: int = 10_000,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Copy hard-ID claims from single local authority matches to document entities.

    This is an evidence repair, not a merge path. It uses the active resolution
    contract to decide which namespaces are entity-unique and only applies to
    non-person-like entity types where exactly one active same-name authority
    entity already has a valid claim in those namespaces.
    """

    normalized_entity_type = _normalize_key(entity_type_name)
    if not normalized_entity_type:
        return skipped_payload(entity_type_name, "missing_entity_type")
    if is_person_like_entity_type(normalized_entity_type):
        return skipped_payload(normalized_entity_type, "person_like_entity_type")
    contract = _active_contract(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=normalized_entity_type,
    )
    if contract is None:
        return skipped_payload(normalized_entity_type, "missing_active_contract")
    if contract.strategy == RESOLUTION_STRATEGY_DISABLED:
        return skipped_payload(normalized_entity_type, "resolution_strategy_disabled")
    namespaces = sorted(entity_unique_identifier_namespaces(contract))
    if not namespaces:
        return skipped_payload(normalized_entity_type, "no_entity_unique_namespaces")

    safe_limit = max(0, int(limit))
    if safe_limit <= 0:
        return result_payload(
            entity_type_name=normalized_entity_type,
            contract_id=contract.id,
            contract_version=contract.version,
            namespaces=namespaces,
            dry_run=dry_run,
            total_proposals=0,
            affected_claims=0,
            samples=[],
        )

    if not _has_local_authority_claim_sources(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=normalized_entity_type,
        namespaces=namespaces,
    ):
        return result_payload(
            entity_type_name=normalized_entity_type,
            contract_id=contract.id,
            contract_version=contract.version,
            namespaces=namespaces,
            dry_run=dry_run,
            total_proposals=0,
            affected_claims=0,
            samples=[],
        )

    if dry_run:
        rows = _select_claim_proposals(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type_name=normalized_entity_type,
            namespaces=namespaces,
            limit=safe_limit,
        )
    else:
        rows = _insert_claim_proposals(
            session,
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type_name=normalized_entity_type,
            namespaces=namespaces,
            contract_id=contract.id,
            contract_version=contract.version,
            limit=safe_limit,
    )
    total_proposals = max((int(row["total_proposals"] or 0) for row in rows), default=0)
    return result_payload(
        entity_type_name=normalized_entity_type,
        contract_id=contract.id,
        contract_version=contract.version,
        namespaces=namespaces,
        dry_run=dry_run,
        total_proposals=total_proposals,
        affected_claims=len(rows),
        samples=[proposal_sample(row) for row in rows[:10]],
    )


def _select_claim_proposals(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    namespaces: list[str],
    limit: int,
) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            _proposal_cte()
            + """
            SELECT
                count(*) OVER ()::bigint AS total_proposals,
                target_entity_id,
                target_canonical_name,
                authority_entity_id,
                authority_canonical_name,
                authority_claim_id,
                namespace_name,
                normalized_value
            FROM selected_proposals
            ORDER BY target_canonical_name, target_entity_id, namespace_name
            """
        ),
        _params(
            tenant_id=tenant_id,
            project_id=project_id,
            entity_type_name=entity_type_name,
            namespaces=namespaces,
            limit=limit,
        ),
    ).mappings()
    return [dict(row) for row in rows]


def _insert_claim_proposals(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    namespaces: list[str],
    contract_id: uuid.UUID,
    contract_version: int,
    limit: int,
) -> list[dict[str, Any]]:
    rows = session.execute(
        text(
            _proposal_cte()
            + """
            , inserted AS (
                INSERT INTO entity_identifier_claims (
                    id,
                    created_at,
                    updated_at,
                    tenant_id,
                    project_id,
                    entity_id,
                    entity_type_name,
                    namespace_id,
                    namespace_name,
                    raw_value,
                    normalized_value,
                    source_asset_kind,
                    source_asset_id,
                    source_locator,
                    confidence,
                    validation_status,
                    metadata_json
                )
                SELECT
                    gen_random_uuid(),
                    now(),
                    now(),
                    :tenant_id,
                    :project_id,
                    target_entity_id,
                    :entity_type,
                    namespace_id,
                    namespace_name,
                    raw_value,
                    normalized_value,
                    source_asset_kind,
                    source_asset_id,
                    jsonb_build_object(
                        'target_entity_id', target_entity_id::text,
                        'target_canonical_name', target_canonical_name,
                        'authority_entity_id', authority_entity_id::text,
                        'authority_canonical_name', authority_canonical_name,
                        'authority_claim_id', authority_claim_id::text,
                        'matched_normalized_name', normalized_name
                    ),
                    confidence,
                    validation_status,
                    jsonb_build_object(
                        'source', 'document_authority.local_authority_claim_copy',
                        'authority_entity_id', authority_entity_id::text,
                        'authority_claim_id', authority_claim_id::text,
                        'contract_id', CAST(:contract_id AS text),
                        'contract_version', :contract_version,
                        'match_policy', 'single_same_name_local_authority'
                    )
                FROM selected_proposals
                RETURNING
                    entity_id AS target_entity_id,
                    namespace_name,
                    normalized_value
            )
            SELECT
                (SELECT count(*)::bigint FROM proposal_rows) AS total_proposals,
                selected.target_entity_id,
                selected.target_canonical_name,
                selected.authority_entity_id,
                selected.authority_canonical_name,
                selected.authority_claim_id,
                selected.namespace_name,
                selected.normalized_value
            FROM selected_proposals selected
            JOIN inserted
              ON inserted.target_entity_id = selected.target_entity_id
             AND inserted.namespace_name = selected.namespace_name
             AND inserted.normalized_value = selected.normalized_value
            ORDER BY selected.target_canonical_name, selected.target_entity_id,
                     selected.namespace_name
            """
        ),
        {
            **_params(
                tenant_id=tenant_id,
                project_id=project_id,
                entity_type_name=entity_type_name,
                namespaces=namespaces,
                limit=limit,
            ),
            "contract_id": contract_id,
            "contract_version": contract_version,
        },
    ).mappings()
    return [dict(row) for row in rows]


def _has_local_authority_claim_sources(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    namespaces: list[str],
) -> bool:
    row = session.execute(
        text(_authority_source_exists_sql()),
        {
            "tenant_id": tenant_id,
            "project_id": project_id,
            "entity_type": entity_type_name,
            "namespaces": namespaces,
            "document_kind": AssetKind.DOCUMENT.value,
            "valid_status": IDENTIFIER_CLAIM_VALID,
        },
    ).first()
    return row is not None


def _authority_source_exists_sql() -> str:
    return """
        SELECT 1
        FROM entities e
        JOIN entity_identifier_claims claim
          ON claim.project_id = e.project_id
         AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL) OR claim.tenant_id = :tenant_id)
         AND claim.entity_id = e.id
         AND claim.entity_type_name = :entity_type
         AND claim.revoked_at IS NULL
         AND claim.namespace_name = ANY(:namespaces)
         AND claim.validation_status = :valid_status
        WHERE e.project_id = :project_id
          AND ((:tenant_id IS NULL AND e.tenant_id IS NULL) OR e.tenant_id = :tenant_id)
          AND e.archived_at IS NULL
          AND e.entity_type = :entity_type
          AND e.source_asset_kind IS DISTINCT FROM :document_kind
          AND claim.project_id = :project_id
          AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL) OR claim.tenant_id = :tenant_id)
        LIMIT 1
    """


def _proposal_cte() -> str:
    return """
        WITH target_entities AS MATERIALIZED (
            SELECT
                e.id AS target_entity_id,
                e.canonical_name AS target_canonical_name,
                e.source_asset_kind,
                e.source_asset_id,
                nullif(lower(regexp_replace(trim(e.canonical_name), '\\s+', ' ', 'g')), '')
                    AS normalized_name
            FROM entities e
            JOIN documents d ON d.id = e.source_asset_id
                AND d.project_id = e.project_id
                AND ((:tenant_id IS NULL AND d.tenant_id IS NULL)
                     OR d.tenant_id = :tenant_id)
            WHERE e.project_id = :project_id
              AND ((:tenant_id IS NULL AND e.tenant_id IS NULL) OR e.tenant_id = :tenant_id)
              AND e.archived_at IS NULL
              AND e.entity_type = :entity_type
              AND e.source_asset_kind = :document_kind
        ),
        target_names AS MATERIALIZED (
            SELECT DISTINCT normalized_name
            FROM target_entities
            WHERE normalized_name IS NOT NULL
        ),
        authority_entities AS MATERIALIZED (
            SELECT DISTINCT
                e.id AS authority_entity_id,
                e.canonical_name AS authority_canonical_name,
                nullif(lower(regexp_replace(trim(e.canonical_name), '\\s+', ' ', 'g')), '')
                    AS normalized_name
            FROM entities e
            JOIN target_names target_name
              ON target_name.normalized_name = nullif(
                    lower(regexp_replace(trim(e.canonical_name), '\\s+', ' ', 'g')),
                    ''
                 )
            JOIN entity_identifier_claims claim
              ON claim.project_id = e.project_id
             AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL)
                  OR claim.tenant_id = :tenant_id)
             AND claim.entity_id = e.id
             AND claim.revoked_at IS NULL
             AND claim.namespace_name = ANY(:namespaces)
             AND claim.validation_status = :valid_status
            WHERE e.project_id = :project_id
              AND ((:tenant_id IS NULL AND e.tenant_id IS NULL) OR e.tenant_id = :tenant_id)
              AND e.archived_at IS NULL
              AND e.entity_type = :entity_type
              AND e.source_asset_kind IS DISTINCT FROM :document_kind
        ),
        authority_counts AS (
            SELECT normalized_name, count(*)::bigint AS authority_entity_count
            FROM authority_entities
            WHERE normalized_name IS NOT NULL
            GROUP BY normalized_name
        ),
        authority_claims AS (
            SELECT DISTINCT ON (
                authority.authority_entity_id,
                claim.namespace_name,
                claim.normalized_value
            )
                authority.normalized_name,
                authority.authority_entity_id,
                authority.authority_canonical_name,
                claim.id AS authority_claim_id,
                claim.namespace_id,
                claim.namespace_name,
                claim.raw_value,
                claim.normalized_value,
                claim.confidence,
                claim.validation_status
            FROM authority_entities authority
            JOIN authority_counts counts
              ON counts.normalized_name = authority.normalized_name
             AND counts.authority_entity_count = 1
            JOIN entity_identifier_claims claim
              ON claim.project_id = :project_id
             AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL)
                  OR claim.tenant_id = :tenant_id)
             AND claim.entity_id = authority.authority_entity_id
             AND claim.revoked_at IS NULL
             AND claim.namespace_name = ANY(:namespaces)
             AND claim.validation_status = :valid_status
            ORDER BY authority.authority_entity_id, claim.namespace_name,
                     claim.normalized_value, claim.updated_at DESC, claim.id
        ),
        proposal_rows AS (
            SELECT
                target.target_entity_id,
                target.target_canonical_name,
                target.source_asset_kind,
                target.source_asset_id,
                target.normalized_name,
                claim.authority_entity_id,
                claim.authority_canonical_name,
                claim.authority_claim_id,
                claim.namespace_id,
                claim.namespace_name,
                claim.raw_value,
                claim.normalized_value,
                claim.confidence,
                claim.validation_status,
                row_number() OVER (
                    PARTITION BY target.target_entity_id, claim.namespace_name,
                                 claim.normalized_value
                    ORDER BY claim.authority_claim_id
                ) AS proposal_rank
            FROM target_entities target
            JOIN authority_claims claim
              ON claim.normalized_name = target.normalized_name
             AND claim.authority_entity_id != target.target_entity_id
            WHERE target.normalized_name IS NOT NULL
              AND NOT EXISTS (
                  SELECT 1
                  FROM entity_identifier_claims existing
                  WHERE existing.project_id = :project_id
                    AND ((:tenant_id IS NULL AND existing.tenant_id IS NULL)
                         OR existing.tenant_id = :tenant_id)
                    AND existing.entity_id = target.target_entity_id
                    AND existing.revoked_at IS NULL
                    AND existing.namespace_name = claim.namespace_name
              )
        ),
        selected_proposals AS (
            SELECT *
            FROM proposal_rows
            WHERE proposal_rank = 1
            ORDER BY target_canonical_name, target_entity_id, namespace_name
            LIMIT :limit
        )
    """


def _params(
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    namespaces: list[str],
    limit: int,
) -> dict[str, Any]:
    return {
        "tenant_id": tenant_id,
        "project_id": project_id,
        "entity_type": entity_type_name,
        "namespaces": namespaces,
        "document_kind": AssetKind.DOCUMENT.value,
        "valid_status": IDENTIFIER_CLAIM_VALID,
        "limit": limit,
    }


__all__ = ["backfill_document_authority_identifier_claims_for_project"]
