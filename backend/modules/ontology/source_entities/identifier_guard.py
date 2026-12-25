"""Identifier safety checks for source entity projection."""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim
from backend.models.knowledge.ontology_entity_contributions import OntologyEntityContribution
from backend.modules.assets import AssetKind
from backend.modules.ontology.identity_resolution.claims.claims import (
    extract_identifier_claims_from_properties,
    extract_identifier_claims_from_source_path,
)
from backend.modules.ontology.identity_resolution.common import _active_contract
from backend.modules.ontology.identity_resolution.types import (
    DEFAULT_HARD_NAMESPACES_BY_TYPE,
    entity_unique_identifier_namespaces,
)


def hard_identifier_conflicts_entity(
    session: Session,
    *,
    contribution: OntologyEntityContribution,
    entity: Entity,
) -> bool:
    namespaces = _entity_unique_namespaces(session, contribution)
    if not namespaces:
        return False
    contribution_claims = _identifier_values_for_contribution(
        session,
        contribution,
        namespaces=namespaces,
    )
    if not contribution_claims:
        return False
    entity_claims = _identifier_values_for_entity(
        session,
        entity,
        namespaces=namespaces,
        exclude_contribution_id=contribution.id,
    )
    if not entity_claims:
        return False
    for namespace, values in contribution_claims.items():
        existing = entity_claims.get(namespace)
        if existing and values.isdisjoint(existing):
            return True
    return False


def hard_identifier_matches_entity(
    session: Session,
    *,
    contribution: OntologyEntityContribution,
    entity: Entity,
) -> bool:
    """Return true when contribution and entity share a trusted unique identifier."""

    namespaces = _entity_unique_namespaces(session, contribution)
    if not namespaces:
        return False
    contribution_claims = _identifier_values_for_contribution(
        session,
        contribution,
        namespaces=namespaces,
    )
    if not contribution_claims:
        return False
    entity_claims = _identifier_values_for_entity(
        session,
        entity,
        namespaces=namespaces,
        exclude_contribution_id=contribution.id,
    )
    if not entity_claims:
        return False
    for namespace, values in contribution_claims.items():
        existing = entity_claims.get(namespace)
        if existing and not values.isdisjoint(existing):
            return True
    return False


def repoint_identifier_claims_for_contribution(
    session: Session,
    *,
    contribution: OntologyEntityContribution,
    entity: Entity,
) -> None:
    stmt = select(EntityIdentifierClaim).where(
        col(EntityIdentifierClaim.ontology_entity_contribution_id) == contribution.id,
        col(EntityIdentifierClaim.revoked_at).is_(None),
    )
    if contribution.tenant_id is None:
        stmt = stmt.where(col(EntityIdentifierClaim.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityIdentifierClaim.tenant_id) == contribution.tenant_id)
    with session.no_autoflush:
        claims = list(session.exec(stmt))
    for claim in claims:
        if claim.project_id != contribution.project_id:
            continue
        claim.entity_id = entity.id
        claim.entity_type_name = contribution.entity_type
        claim.source_asset_kind = contribution.source_asset_kind
        claim.source_asset_id = contribution.source_asset_id
        claim.source_locator = contribution.source_locator
        claim.source_materialization_id = contribution.source_materialization_id
        claim.projection_run_id = contribution.projection_run_id
        session.add(claim)


def _entity_unique_namespaces(
    session: Session,
    contribution: OntologyEntityContribution,
) -> set[str]:
    contract = _active_contract(
        session,
        tenant_id=contribution.tenant_id,
        project_id=contribution.project_id,
        entity_type_name=contribution.entity_type,
    )
    if contract is not None:
        return entity_unique_identifier_namespaces(contract)
    return set(DEFAULT_HARD_NAMESPACES_BY_TYPE.get(contribution.entity_type, ()))


def _identifier_values_for_contribution(
    session: Session,
    contribution: OntologyEntityContribution,
    *,
    namespaces: set[str],
) -> dict[str, set[str]]:
    claims = extract_identifier_claims_from_properties(
        entity_type_name=contribution.entity_type,
        properties=dict(contribution.entity_properties or {}),
    )
    values = _claim_values_by_namespace(claims, namespaces=namespaces)
    stmt = (
        select(EntityIdentifierClaim)
        .where(col(EntityIdentifierClaim.project_id) == contribution.project_id)
        .where(col(EntityIdentifierClaim.revoked_at).is_(None))
        .where(col(EntityIdentifierClaim.namespace_name).in_(sorted(namespaces)))
        .where(col(EntityIdentifierClaim.ontology_entity_contribution_id) == contribution.id)
    )
    if contribution.tenant_id is None:
        stmt = stmt.where(col(EntityIdentifierClaim.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityIdentifierClaim.tenant_id) == contribution.tenant_id)
    for claim in session.exec(stmt):
        values.setdefault(claim.namespace_name, set()).add(claim.normalized_value)
    return values


def _identifier_values_for_entity(
    session: Session,
    entity: Entity,
    *,
    namespaces: set[str],
    exclude_contribution_id: uuid.UUID | None,
) -> dict[str, set[str]]:
    claims = extract_identifier_claims_from_properties(
        entity_type_name=entity.entity_type,
        properties=dict(entity.properties or {}),
    )
    claims.extend(
        extract_identifier_claims_from_source_path(
            entity_type_name=entity.entity_type,
            source_path=_source_path_for_entity(session, entity),
        )
    )
    values = _claim_values_by_namespace(claims, namespaces=namespaces)
    stmt = (
        select(EntityIdentifierClaim)
        .where(col(EntityIdentifierClaim.entity_id) == entity.id)
        .where(col(EntityIdentifierClaim.revoked_at).is_(None))
        .where(col(EntityIdentifierClaim.namespace_name).in_(sorted(namespaces)))
    )
    if entity.tenant_id is None:
        stmt = stmt.where(col(EntityIdentifierClaim.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityIdentifierClaim.tenant_id) == entity.tenant_id)
    for claim in session.exec(stmt):
        if (
            exclude_contribution_id is not None
            and claim.ontology_entity_contribution_id == exclude_contribution_id
        ):
            continue
        values.setdefault(claim.namespace_name, set()).add(claim.normalized_value)
    return values


def _claim_values_by_namespace(
    claims: list[Any],
    *,
    namespaces: set[str],
) -> dict[str, set[str]]:
    values: dict[str, set[str]] = {}
    for claim in claims:
        if claim.namespace_name not in namespaces:
            continue
        values.setdefault(claim.namespace_name, set()).add(claim.normalized_value)
    return values


def _source_path_for_entity(session: Session, entity: Entity) -> str | None:
    if entity.source_asset_kind != AssetKind.DOCUMENT.value or entity.source_asset_id is None:
        return None
    from backend.models.documents.documents import Document

    document = session.get(Document, entity.source_asset_id)
    if document is None or document.tenant_id != entity.tenant_id:
        return None
    return document.source_path


__all__ = [
    "hard_identifier_conflicts_entity",
    "hard_identifier_matches_entity",
    "repoint_identifier_claims_for_contribution",
]
