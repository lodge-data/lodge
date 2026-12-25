"""Hard-identifier conflict checks over an entity's identifier claims.

Split out of ``candidates.py``. Self-contained: consumed by
``_score_and_classify_pairs`` (still in ``candidates.py``) and by the
``composite_keys`` candidate lane.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import EntityIdentifierClaim

_CLAIM_LOOKUP_CHUNK_SIZE = 1_000


@dataclass(frozen=True)
class _ClaimValue:
    namespace_name: str
    normalized_value: str
    source_asset_id: uuid.UUID | None


def _hard_identifier_conflicts(
    left_id: uuid.UUID,
    right_id: uuid.UUID,
    *,
    hard_namespaces: set[str],
    source_asset_namespaces: set[str] | None = None,
    claims_by_entity: dict[uuid.UUID, list[_ClaimValue]],
    ignore_namespace: str | None = None,
) -> list[dict[str, Any]]:
    conflicts: list[dict[str, Any]] = []
    left_claims = claims_by_entity.get(left_id, [])
    right_claims = claims_by_entity.get(right_id, [])
    for namespace in sorted(hard_namespaces):
        if namespace == ignore_namespace:
            continue
        left_values = {
            claim.normalized_value for claim in left_claims if claim.namespace_name == namespace
        }
        right_values = {
            claim.normalized_value for claim in right_claims if claim.namespace_name == namespace
        }
        if left_values and right_values and left_values.isdisjoint(right_values):
            conflicts.append(
                {
                    "namespace": namespace,
                    "left_values": sorted(left_values),
                    "right_values": sorted(right_values),
                    "scope": "project",
                }
            )
    for namespace in sorted((source_asset_namespaces or set()) - hard_namespaces):
        if namespace == ignore_namespace:
            continue
        left_by_source = _values_by_source_asset(left_claims, namespace=namespace)
        right_by_source = _values_by_source_asset(right_claims, namespace=namespace)
        for source_asset_id in sorted(set(left_by_source) & set(right_by_source), key=str):
            left_values = left_by_source[source_asset_id]
            right_values = right_by_source[source_asset_id]
            if left_values.isdisjoint(right_values):
                conflicts.append(
                    {
                        "namespace": namespace,
                        "left_values": sorted(left_values),
                        "right_values": sorted(right_values),
                        "scope": "source_asset",
                        "source_asset_id": str(source_asset_id),
                    }
                )
    return conflicts


def _values_by_source_asset(
    claims: list[_ClaimValue],
    *,
    namespace: str,
) -> dict[uuid.UUID, set[str]]:
    values: dict[uuid.UUID, set[str]] = defaultdict(set)
    for claim in claims:
        if claim.namespace_name == namespace and claim.source_asset_id is not None:
            values[claim.source_asset_id].add(claim.normalized_value)
    return values


def _claims_by_entity(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_ids: set[uuid.UUID],
) -> dict[uuid.UUID, list[_ClaimValue]]:
    if not entity_ids:
        return {}
    claims: dict[uuid.UUID, list[_ClaimValue]] = defaultdict(list)
    sorted_ids = sorted(entity_ids, key=str)
    for index in range(0, len(sorted_ids), _CLAIM_LOOKUP_CHUNK_SIZE):
        chunk = tuple(sorted_ids[index : index + _CLAIM_LOOKUP_CHUNK_SIZE])
        stmt = (
            select(
                col(EntityIdentifierClaim.entity_id),
                col(EntityIdentifierClaim.namespace_name),
                col(EntityIdentifierClaim.normalized_value),
                col(EntityIdentifierClaim.source_asset_id),
            )
            .where(col(EntityIdentifierClaim.project_id) == project_id)
            .where(col(EntityIdentifierClaim.entity_id).in_(chunk))
            .where(col(EntityIdentifierClaim.revoked_at).is_(None))
        )
        if tenant_id is None:
            stmt = stmt.where(col(EntityIdentifierClaim.tenant_id).is_(None))
        else:
            stmt = stmt.where(col(EntityIdentifierClaim.tenant_id) == tenant_id)
        for entity_id, namespace_name, normalized_value, source_asset_id in session.exec(stmt):
            if entity_id is not None:
                claims[entity_id].append(
                    _ClaimValue(
                        namespace_name=str(namespace_name),
                        normalized_value=str(normalized_value),
                        source_asset_id=source_asset_id,
                    )
                )
    return claims
