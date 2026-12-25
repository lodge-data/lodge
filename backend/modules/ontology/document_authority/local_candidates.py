"""Local authority candidate lookup for document-derived entity groups."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.identity_resolution import IDENTIFIER_CLAIM_VALID


def attach_local_authority_candidates(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    namespaces: list[str],
    groups: list[dict[str, Any]],
    max_candidates_per_group: int,
) -> None:
    names = [str(group["normalized_name"]) for group in groups]
    if not names:
        return
    candidates_by_name = local_authority_candidates_by_name(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        entity_type_name=entity_type_name,
        namespaces=namespaces,
        normalized_names=names,
        max_candidates_per_group=max_candidates_per_group,
    )
    for group in groups:
        normalized_name = str(group["normalized_name"])
        payload = candidates_by_name.get(normalized_name, {"total": 0, "candidates": []})
        total = int(payload["total"])
        candidates = list(payload["candidates"])
        group["local_authority_candidate_count"] = total
        group["local_authority_candidates_truncated"] = total > len(candidates)
        group["local_authority_candidates"] = candidates


def local_authority_candidates_by_name(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_type_name: str,
    namespaces: list[str],
    normalized_names: list[str],
    max_candidates_per_group: int,
) -> dict[str, dict[str, Any]]:
    if max_candidates_per_group <= 0:
        return {}
    rows = session.execute(
        text(
            """
            WITH authority_entities AS (
                SELECT
                    e.id,
                    e.canonical_name,
                    nullif(lower(regexp_replace(trim(e.canonical_name), '\\s+', ' ', 'g')), '')
                        AS normalized_name,
                    count(*) OVER (
                        PARTITION BY nullif(
                            lower(regexp_replace(trim(e.canonical_name), '\\s+', ' ', 'g')),
                            ''
                        )
                    )::bigint AS total_candidates,
                    row_number() OVER (
                        PARTITION BY nullif(
                            lower(regexp_replace(trim(e.canonical_name), '\\s+', ' ', 'g')),
                            ''
                        )
                        ORDER BY e.canonical_name, e.id
                    ) AS candidate_rank
                FROM entities e
                WHERE e.project_id = :project_id
                  AND ((:tenant_id IS NULL AND e.tenant_id IS NULL) OR e.tenant_id = :tenant_id)
                  AND e.archived_at IS NULL
                  AND e.entity_type = :entity_type
                  AND nullif(lower(regexp_replace(trim(e.canonical_name), '\\s+', ' ', 'g')), '')
                      = ANY(:normalized_names)
                  AND EXISTS (
                      SELECT 1
                      FROM entity_identifier_claims claim
                      WHERE claim.project_id = e.project_id
                        AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL)
                             OR claim.tenant_id = :tenant_id)
                        AND claim.entity_id = e.id
                        AND claim.revoked_at IS NULL
                        AND claim.namespace_name = ANY(:namespaces)
                        AND claim.validation_status = :valid_status
                  )
            )
            SELECT
                authority.normalized_name,
                authority.total_candidates,
                authority.id AS entity_id,
                authority.canonical_name,
                claim.namespace_name,
                claim.normalized_value
            FROM authority_entities authority
            JOIN entity_identifier_claims claim
              ON claim.project_id = :project_id
             AND ((:tenant_id IS NULL AND claim.tenant_id IS NULL)
                  OR claim.tenant_id = :tenant_id)
             AND claim.entity_id = authority.id
             AND claim.revoked_at IS NULL
             AND claim.namespace_name = ANY(:namespaces)
             AND claim.validation_status = :valid_status
            WHERE authority.candidate_rank <= :max_candidates
            ORDER BY authority.normalized_name, authority.canonical_name, authority.id,
                     claim.namespace_name, claim.normalized_value
            """
        ),
        {
            "project_id": project_id,
            "tenant_id": tenant_id,
            "entity_type": entity_type_name,
            "namespaces": namespaces,
            "normalized_names": normalized_names,
            "max_candidates": max_candidates_per_group,
            "valid_status": IDENTIFIER_CLAIM_VALID,
        },
    ).mappings()
    by_name: dict[str, dict[str, Any]] = {}
    candidate_index: dict[tuple[str, uuid.UUID], dict[str, Any]] = {}
    for row in rows:
        normalized_name = str(row["normalized_name"])
        payload = by_name.setdefault(
            normalized_name,
            {"total": int(row["total_candidates"] or 0), "candidates": []},
        )
        key = (normalized_name, row["entity_id"])
        candidate = candidate_index.get(key)
        if candidate is None:
            candidate = {
                "entity_id": str(row["entity_id"]),
                "canonical_name": row["canonical_name"],
                "identifier_claims": [],
                "_claim_keys": set(),
            }
            candidate_index[key] = candidate
            payload["candidates"].append(candidate)
        claim_key = (row["namespace_name"], row["normalized_value"])
        if claim_key not in candidate["_claim_keys"]:
            candidate["_claim_keys"].add(claim_key)
            candidate["identifier_claims"].append(
                {
                    "namespace": row["namespace_name"],
                    "normalized_value": row["normalized_value"],
                }
            )
    for payload in by_name.values():
        for candidate in payload["candidates"]:
            candidate.pop("_claim_keys", None)
    return by_name
