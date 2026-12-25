"""Entity resolution and relationship helpers for ontology contracts."""

from __future__ import annotations

import uuid

from sqlalchemy import or_
from sqlmodel import Session, col, select

from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.knowledge.relationship_type_definitions import (
    ENTITY_TYPE_WILDCARD,
    RelationshipTypeDefinition,
)
from backend.modules.ontology.asset_contracts.types import (
    CONTRACT_MODE_ENTITIES_ONLY,
    ContractComponentStatus,
    EffectiveEntityResolutionContract,
    OntologyContractComponent,
    OntologyContractMode,
)
from backend.modules.ontology.asset_contracts.utils import _tenant_filter


def _relationship_component(
    *,
    mode: OntologyContractMode,
    explicit_relationship_projectors: tuple[str, ...],
    inferred_relationship_type_ids: tuple[uuid.UUID, ...],
) -> OntologyContractComponent:
    count = len(explicit_relationship_projectors) + len(inferred_relationship_type_ids)
    if mode == CONTRACT_MODE_ENTITIES_ONLY:
        return OntologyContractComponent(
            key="deterministic_relationship_projection",
            required=False,
            status="disabled",
            reason="Relationships are intentionally disabled by the ontology contract.",
        )
    if count == 0:
        return OntologyContractComponent(
            key="deterministic_relationship_projection",
            required=True,
            status="missing",
            reason=(
                "The contract requires relationships, but no relationship projector is configured."
            ),
        )
    return OntologyContractComponent(
        key="deterministic_relationship_projection",
        required=True,
        status="configured",
        reason=f"{count} relationship projector(s) are configured.",
    )


def _operational_entity_types(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    entity_types: tuple[str, ...],
) -> frozenset[str]:
    """The declared operational-stratum types among ``entity_types``."""
    if project_id is None or not entity_types:
        return frozenset()
    statement = select(EntityTypeDefinition.name).where(
        col(EntityTypeDefinition.project_id) == project_id,
        col(EntityTypeDefinition.name).in_(entity_types),
        col(EntityTypeDefinition.stratum) == STRATUM_OPERATIONAL,
        col(EntityTypeDefinition.deprecated_at).is_(None),
    )
    return frozenset(session.exec(_tenant_filter(statement, EntityTypeDefinition, tenant_id)))


def _resolution_components(
    *,
    entity_types: tuple[str, ...],
    contracts: dict[str, EffectiveEntityResolutionContract],
    operational_types: frozenset[str] = frozenset(),
    source_identity_types: frozenset[str] = frozenset(),
) -> tuple[OntologyContractComponent, ...]:
    return tuple(
        _resolution_component(
            entity_type,
            contracts.get(entity_type),
            operational=entity_type in operational_types,
            source_identity=entity_type in source_identity_types,
        )
        for entity_type in entity_types
    )


def _resolution_component(
    entity_type: str,
    contract: EffectiveEntityResolutionContract | None,
    *,
    operational: bool,
    source_identity: bool,
) -> OntologyContractComponent:
    required = True
    status: ContractComponentStatus = "configured"
    if contract is not None:
        reason = (
            f"{entity_type} uses contract v{contract.version} "
            "for hard IDs, Splink candidates, and review thresholds."
        )
    elif operational:
        # Operational objects (cases, reviews, queue items) are never
        # identity-resolved; the mapping's identity columns are their
        # identity. Demanding a contract blocked every such mapping.
        required, status = False, "disabled"
        reason = (
            f"{entity_type} is an operational type; its identity comes from "
            "the mapping's identity columns, not entity resolution."
        )
    elif source_identity:
        # The mapping declares how a record is identified, and its build
        # writes that contract before resolution runs. Demanding the
        # contract first blocked the very build that creates it.
        reason = (
            f"{entity_type} is identified by its mapping's identity columns; "
            "its resolution contract is created when the mapping builds."
        )
    else:
        status = "missing"
        reason = f"No entity resolution contract is configured for {entity_type}."
    return OntologyContractComponent(
        key=f"entity_resolution:{entity_type}", required=required, status=status, reason=reason
    )


def _resolution_contracts_for_entity_types(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    entity_types: tuple[str, ...],
) -> dict[str, EffectiveEntityResolutionContract]:
    return {
        entity_type: contract
        for entity_type in entity_types
        if (
            contract := resolve_entity_resolution_contract(
                session,
                tenant_id=tenant_id,
                project_id=project_id,
                entity_type=entity_type,
            )
        )
        is not None
    }


def _resolution_contracts_for_project(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
) -> dict[str, EffectiveEntityResolutionContract]:
    if project_id is None:
        return {}
    stmt = (
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project_id)
        .where(col(EntityResolutionContract.enabled).is_(True))
        .order_by(
            col(EntityResolutionContract.entity_type_name),
            col(EntityResolutionContract.version).desc(),
            col(EntityResolutionContract.updated_at).desc(),
        )
    )
    stmt = _tenant_filter(stmt, EntityResolutionContract, tenant_id)
    contracts: dict[str, EffectiveEntityResolutionContract] = {}
    rows = list(session.scalars(stmt).all())
    for row in rows:
        if row.entity_type_name in contracts:
            continue
        contracts[row.entity_type_name] = _contract_to_effective(row)
    return contracts


def resolve_entity_resolution_contract(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID | None,
    entity_type: str,
) -> EffectiveEntityResolutionContract | None:
    entity_type = str(entity_type or "").strip().lower()
    if not entity_type or project_id is None:
        return None
    stmt = (
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project_id)
        .where(col(EntityResolutionContract.entity_type_name) == entity_type)
        .where(col(EntityResolutionContract.enabled).is_(True))
        .order_by(
            col(EntityResolutionContract.version).desc(),
            col(EntityResolutionContract.updated_at).desc(),
            col(EntityResolutionContract.id).desc(),
        )
    )
    stmt = _tenant_filter(stmt, EntityResolutionContract, tenant_id)
    row = session.scalar(stmt.limit(1))
    if row is None:
        return None
    return _contract_to_effective(row)


def _contract_to_effective(row: EntityResolutionContract) -> EffectiveEntityResolutionContract:
    return EffectiveEntityResolutionContract(
        entity_type_name=row.entity_type_name,
        contract_id=row.id,
        version=row.version,
        strategy=row.strategy,
        hard_identifier_namespaces=tuple(row.hard_identifier_namespaces or []),
        weak_identifier_namespaces=tuple(row.weak_identifier_namespaces or []),
        auto_apply_confidence=float(row.auto_apply_confidence),
        review_mode=str(row.review_mode),
        source="contract",
    )


def _enabled_relationship_type_ids_for_entities(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    entity_types: tuple[str, ...],
    relationship_types: tuple[str, ...] = (),
) -> tuple[uuid.UUID, ...]:
    if not entity_types:
        return ()
    normalized_entity_types = tuple(
        sorted(
            {
                value
                for entity_type in entity_types
                if (value := str(entity_type or "").strip().lower())
            }
        )
    )
    wildcard_requested = ENTITY_TYPE_WILDCARD in normalized_entity_types
    candidate_entity_types = tuple(
        sorted(
            {
                ENTITY_TYPE_WILDCARD,
                *normalized_entity_types,
            }
        )
    )
    stmt = (
        select(RelationshipTypeDefinition.id)
        .where(col(RelationshipTypeDefinition.project_id) == project_id)
        .where(col(RelationshipTypeDefinition.inference_enabled).is_(True))
        .where(col(RelationshipTypeDefinition.deprecated_at).is_(None))
    )
    if relationship_types:
        stmt = stmt.where(col(RelationshipTypeDefinition.name).in_(relationship_types))
    if not wildcard_requested:
        stmt = stmt.where(
            or_(
                col(RelationshipTypeDefinition.from_entity_type).in_(candidate_entity_types),
                col(RelationshipTypeDefinition.to_entity_type).in_(candidate_entity_types),
            )
        )
    stmt = stmt.order_by(col(RelationshipTypeDefinition.name), col(RelationshipTypeDefinition.id))
    stmt = _tenant_filter(stmt, RelationshipTypeDefinition, tenant_id)
    return tuple(session.scalars(stmt).all())


__all__ = [
    "_enabled_relationship_type_ids_for_entities",
    "_relationship_component",
    "_resolution_components",
    "_resolution_contracts_for_entity_types",
    "_resolution_contracts_for_project",
    "resolve_entity_resolution_contract",
]
