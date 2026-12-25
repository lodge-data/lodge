"""Evidence-rich sample payloads for resolution runs and harnesses."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    EntityIdentifierClaim,
    EntityResolutionCandidate,
)
from backend.models.projects.projects import Project


def candidate_sample_payloads(
    session: Session,
    *,
    project: Project,
    candidates: list[EntityResolutionCandidate],
    sample_size: int,
) -> list[dict[str, Any]]:
    selected = candidates[: max(0, sample_size)]
    entity_ids = {
        entity_id
        for candidate in selected
        for entity_id in (candidate.source_entity_id, candidate.candidate_entity_id)
        if entity_id is not None
    }
    entities = _sample_entities(session, project=project, entity_ids=entity_ids)
    claims = _sample_claims(session, project=project, entity_ids=entity_ids)
    samples: list[dict[str, Any]] = []
    for candidate in selected:
        source_entity = (
            entities.get(candidate.source_entity_id)
            if candidate.source_entity_id is not None
            else None
        )
        source_claims = (
            claims.get(candidate.source_entity_id, [])
            if candidate.source_entity_id is not None
            else []
        )
        candidate_entity = (
            entities.get(candidate.candidate_entity_id)
            if candidate.candidate_entity_id is not None
            else None
        )
        candidate_claims = (
            claims.get(candidate.candidate_entity_id, [])
            if candidate.candidate_entity_id is not None
            else []
        )
        samples.append(
            {
                "pair_key": candidate.pair_key,
                "action": candidate.action,
                "score": candidate.score,
                "source_kind": candidate.source_kind,
                "explanation": candidate.explanation,
                "evidence": dict(candidate.evidence or {}),
                "source_entity": _sample_entity_payload(
                    source_entity,
                    claims=source_claims,
                ),
                "candidate_entity": _sample_entity_payload(
                    candidate_entity,
                    claims=candidate_claims,
                ),
            }
        )
    return samples


def _sample_entities(
    session: Session,
    *,
    project: Project,
    entity_ids: set[uuid.UUID],
) -> dict[uuid.UUID, Entity]:
    if not entity_ids:
        return {}
    stmt = (
        select(Entity)
        .where(col(Entity.project_id) == project.id)
        .where(col(Entity.id).in_(tuple(entity_ids)))
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(Entity.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(Entity.tenant_id) == project.tenant_id)
    return {entity.id: entity for entity in session.exec(stmt)}


def _sample_claims(
    session: Session,
    *,
    project: Project,
    entity_ids: set[uuid.UUID],
) -> dict[uuid.UUID, list[dict[str, Any]]]:
    if not entity_ids:
        return {}
    stmt = (
        select(EntityIdentifierClaim)
        .where(col(EntityIdentifierClaim.project_id) == project.id)
        .where(col(EntityIdentifierClaim.entity_id).in_(tuple(entity_ids)))
        .where(col(EntityIdentifierClaim.revoked_at).is_(None))
        .order_by(
            col(EntityIdentifierClaim.entity_id),
            col(EntityIdentifierClaim.namespace_name),
            col(EntityIdentifierClaim.normalized_value),
        )
    )
    if project.tenant_id is None:
        stmt = stmt.where(col(EntityIdentifierClaim.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityIdentifierClaim.tenant_id) == project.tenant_id)
    rows: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for claim in session.exec(stmt):
        if claim.entity_id is None:
            continue
        rows.setdefault(claim.entity_id, []).append(
            {
                "namespace": claim.namespace_name,
                "raw_value": claim.raw_value,
                "normalized_value": claim.normalized_value,
                "source_path": (claim.metadata_json or {}).get("source_path"),
                "source_asset_kind": claim.source_asset_kind,
                "source_asset_id": str(claim.source_asset_id) if claim.source_asset_id else None,
                "source_locator": claim.source_locator,
            }
        )
    return rows


def _sample_entity_payload(
    entity: Entity | None,
    *,
    claims: list[dict[str, Any]],
) -> dict[str, Any] | None:
    if entity is None:
        return None
    return {
        "id": str(entity.id),
        "entity_type": entity.entity_type,
        "canonical_name": entity.canonical_name,
        "source_asset_kind": entity.source_asset_kind,
        "source_asset_id": str(entity.source_asset_id) if entity.source_asset_id else None,
        "source_locator": entity.source_locator,
        "property_keys": sorted(str(key) for key in (entity.properties or {}).keys())[:50],
        "identifier_claims": claims,
    }
