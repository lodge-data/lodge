"""Source-contract policy for project-wide resolution runs."""

from __future__ import annotations

import json
import uuid
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session, col, select

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    RESOLUTION_STRATEGY_DISABLED,
    EntityResolutionContract,
)
from backend.modules.ontology.identity_resolution.candidates.claim_conflicts import (
    _hard_identifier_conflicts,
)
from backend.modules.ontology.identity_resolution.candidates.property_conflicts import (
    conflicting_property_paths,
)
from backend.modules.ontology.identity_resolution.types import (
    IDENTIFIER_ROLE_ENTITY_UNIQUE,
    IDENTIFIER_ROLE_WEAK_SIGNAL,
    entity_unique_identifier_namespaces,
    identifier_roles_for_contract,
    source_asset_conflict_identifier_namespaces,
    weak_signal_identifier_namespaces,
)

SCORE_DETERMINISTIC_SOURCE_CONTRACTS_METADATA_KEY = "score_deterministic_source_contracts"


@dataclass(frozen=True)
class CandidateSourceContractPolicy:
    blocking_namespaces: set[str]
    hard_namespaces: set[str]
    weak_namespaces: set[str]
    concrete_roles: dict[str, dict[str, str]]
    concrete_source_asset_conflicts: dict[str, set[str]]
    concrete_strategies: dict[str, str]
    blocking_property_rules: list[dict[str, Any]]
    concrete_property_rules: dict[str, list[dict[str, Any]]]


def concrete_resolution_contracts_by_type(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> dict[str, EntityResolutionContract]:
    """Return the newest enabled concrete contract for each entity type."""

    stmt = (
        select(EntityResolutionContract)
        .where(col(EntityResolutionContract.project_id) == project_id)
        .where(col(EntityResolutionContract.enabled).is_(True))
        .where(col(EntityResolutionContract.entity_type_name) != "*")
        .order_by(
            col(EntityResolutionContract.entity_type_name),
            col(EntityResolutionContract.version).desc(),
            col(EntityResolutionContract.updated_at).desc(),
        )
    )
    if tenant_id is None:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(EntityResolutionContract.tenant_id) == tenant_id)

    contracts_by_type: dict[str, EntityResolutionContract] = {}
    for contract in session.exec(stmt):
        contracts_by_type.setdefault(contract.entity_type_name, contract)
    return contracts_by_type


def concrete_identifier_roles_by_type(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
) -> dict[str, dict[str, str]]:
    contracts = concrete_resolution_contracts_by_type(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
    )
    return {
        entity_type: identifier_roles_for_contract(source_contract)
        for entity_type, source_contract in contracts.items()
    }


def wildcard_uses_concrete_source_contracts(
    contract: EntityResolutionContract,
    contracts_by_type: dict[str, Any],
) -> bool:
    return contract.entity_type_name == "*" and bool(contracts_by_type)


def candidate_source_contract_policy(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    contract: EntityResolutionContract,
) -> CandidateSourceContractPolicy:
    concrete_contracts = concrete_resolution_contracts_by_type(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
    )
    concrete_roles = {
        entity_type: identifier_roles_for_contract(source_contract)
        for entity_type, source_contract in concrete_contracts.items()
    }
    concrete_source_asset_conflicts = {
        entity_type: source_asset_conflict_identifier_namespaces(source_contract)
        for entity_type, source_contract in concrete_contracts.items()
    }
    concrete_property_rules = {
        entity_type: list(source_contract.cannot_link_rules or [])
        for entity_type, source_contract in concrete_contracts.items()
    }
    concrete_strategies = {
        entity_type: source_contract.strategy
        for entity_type, source_contract in concrete_contracts.items()
    }
    weak_namespaces = weak_signal_identifier_namespaces(contract)
    blocking_namespaces = set(weak_namespaces)
    blocking_property_rules = list(contract.cannot_link_rules or [])
    if wildcard_uses_concrete_source_contracts(contract, concrete_contracts):
        weak_namespaces = wildcard_weak_identifier_namespaces(contract, concrete_roles)
        blocking_namespaces = wildcard_blocking_identifier_namespaces(
            contract,
            concrete_roles,
        )
        blocking_property_rules = wildcard_blocking_property_rules(
            contract,
            concrete_property_rules,
        )
    return CandidateSourceContractPolicy(
        blocking_namespaces=blocking_namespaces,
        hard_namespaces=entity_unique_identifier_namespaces(contract),
        weak_namespaces=weak_namespaces,
        concrete_roles=concrete_roles,
        concrete_source_asset_conflicts=concrete_source_asset_conflicts,
        concrete_strategies=concrete_strategies,
        blocking_property_rules=blocking_property_rules,
        concrete_property_rules=concrete_property_rules,
    )


def wildcard_blocking_identifier_namespaces(
    contract: EntityResolutionContract,
    roles_by_type: dict[str, dict[str, str]],
) -> set[str]:
    """Use identifiers as candidate evidence without promoting them to hard IDs."""

    namespaces = set(identifier_roles_for_contract(contract))
    for roles in roles_by_type.values():
        namespaces.update(roles)
    return namespaces


def wildcard_weak_identifier_namespaces(
    contract: EntityResolutionContract,
    roles_by_type: dict[str, dict[str, str]],
) -> set[str]:
    roles = identifier_roles_for_contract(contract)
    weak = {namespace for namespace, role in roles.items() if role == IDENTIFIER_ROLE_WEAK_SIGNAL}
    for concrete_roles in roles_by_type.values():
        weak.update(
            namespace
            for namespace, role in concrete_roles.items()
            if role == IDENTIFIER_ROLE_WEAK_SIGNAL
        )
    return weak


def wildcard_blocking_property_rules(
    contract: EntityResolutionContract,
    rules_by_type: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """Union source rules for blocking without changing pair-level semantics."""

    return _deduplicate_rules(
        [
            *list(contract.cannot_link_rules or []),
            *(rule for rules in rules_by_type.values() for rule in rules),
        ]
    )


def pair_hard_identifier_namespaces(
    *,
    contract: Any,
    left_entity_type: str,
    right_entity_type: str,
    roles_by_type: dict[str, dict[str, str]],
) -> set[str]:
    """Resolve hard-ID conflicts from both endpoint contracts.

    A project-wide contract is a fallback for entity types without a concrete
    contract. Once a concrete contract exists, its namespace roles are the
    authority for that endpoint.
    """

    fallback = identifier_roles_for_contract(contract)
    if contract.entity_type_name != "*" or not roles_by_type:
        return {
            namespace
            for namespace, role in fallback.items()
            if role == IDENTIFIER_ROLE_ENTITY_UNIQUE
        }

    left_roles = roles_by_type.get(left_entity_type, fallback)
    right_roles = roles_by_type.get(right_entity_type, fallback)
    return {
        namespace
        for namespace in set(left_roles) & set(right_roles)
        if left_roles[namespace] == IDENTIFIER_ROLE_ENTITY_UNIQUE
        and right_roles[namespace] == IDENTIFIER_ROLE_ENTITY_UNIQUE
    }


def pair_source_asset_conflict_identifier_namespaces(
    *,
    contract: Any,
    left_entity_type: str,
    right_entity_type: str,
    scopes_by_type: dict[str, set[str]],
) -> set[str]:
    """Resolve source-scoped identifier conflicts from both endpoint contracts."""

    fallback = source_asset_conflict_identifier_namespaces(contract)
    if contract.entity_type_name != "*" or not scopes_by_type:
        return fallback
    left_scopes = scopes_by_type.get(left_entity_type, fallback)
    right_scopes = scopes_by_type.get(right_entity_type, fallback)
    return left_scopes & right_scopes


def pair_allows_probabilistic_scoring(
    *,
    contract: Any,
    left_entity_type: str,
    right_entity_type: str,
    strategies_by_type: dict[str, str],
) -> bool:
    """Apply the wildcard contract's explicit source-strategy override."""

    if contract.entity_type_name != "*" or not strategies_by_type:
        return True
    excluded = {RESOLUTION_STRATEGY_DISABLED}
    metadata = dict(getattr(contract, "metadata_json", None) or {})
    if not bool(metadata.get(SCORE_DETERMINISTIC_SOURCE_CONTRACTS_METADATA_KEY)):
        excluded.add(RESOLUTION_STRATEGY_DETERMINISTIC_ONLY)
    return all(
        strategies_by_type.get(entity_type) not in excluded
        for entity_type in (left_entity_type, right_entity_type)
    )


def pair_property_conflict_rules(
    *,
    contract: Any,
    left_entity_type: str,
    right_entity_type: str,
    rules_by_type: dict[str, list[dict[str, Any]]],
) -> list[dict[str, Any]]:
    """Resolve cannot-link property rules from both endpoint contracts."""

    fallback = list(contract.cannot_link_rules or [])
    if contract.entity_type_name != "*" or not rules_by_type:
        return fallback
    return _deduplicate_rules(
        [
            *rules_by_type.get(left_entity_type, fallback),
            *rules_by_type.get(right_entity_type, fallback),
        ]
    )


def hard_identifier_conflicts_by_pair(
    *,
    pair_keys: set[str],
    entity_lookup: dict[uuid.UUID, Any],
    claims_by_entity: dict[uuid.UUID, list[Any]],
    contract: Any,
    roles_by_type: dict[str, dict[str, str]],
    source_asset_conflicts_by_type: dict[str, set[str]],
) -> dict[str, list[dict[str, Any]]]:
    conflicts_by_key: dict[str, list[dict[str, Any]]] = {}
    for key in pair_keys:
        left_id, right_id = (uuid.UUID(part) for part in key.split(":"))
        conflicts = _hard_identifier_conflicts(
            left_id,
            right_id,
            hard_namespaces=pair_hard_identifier_namespaces(
                contract=contract,
                left_entity_type=entity_lookup[left_id].entity_type,
                right_entity_type=entity_lookup[right_id].entity_type,
                roles_by_type=roles_by_type,
            ),
            source_asset_namespaces=pair_source_asset_conflict_identifier_namespaces(
                contract=contract,
                left_entity_type=entity_lookup[left_id].entity_type,
                right_entity_type=entity_lookup[right_id].entity_type,
                scopes_by_type=source_asset_conflicts_by_type,
            ),
            claims_by_entity=claims_by_entity,
        )
        if conflicts:
            conflicts_by_key[key] = conflicts
    return conflicts_by_key


def property_conflicts_by_pair(
    *,
    pair_keys: set[str],
    entity_lookup: dict[uuid.UUID, Any],
    contract: Any,
    rules_by_type: dict[str, list[dict[str, Any]]],
) -> dict[str, list[str]]:
    conflicts_by_key: dict[str, list[str]] = {}
    for key in pair_keys:
        left_id, right_id = (uuid.UUID(part) for part in key.split(":"))
        left = entity_lookup[left_id]
        right = entity_lookup[right_id]
        conflicts = conflicting_property_paths(
            left.properties,
            right.properties,
            rules=pair_property_conflict_rules(
                contract=contract,
                left_entity_type=left.entity_type,
                right_entity_type=right.entity_type,
                rules_by_type=rules_by_type,
            ),
        )
        if conflicts:
            conflicts_by_key[key] = conflicts
    return conflicts_by_key


def _deduplicate_rules(rules: list[dict[str, Any]]) -> list[dict[str, Any]]:
    deduplicated: list[dict[str, Any]] = []
    seen: set[str] = set()
    for rule in rules:
        key = json.dumps(rule, sort_keys=True, separators=(",", ":"))
        if key in seen:
            continue
        seen.add(key)
        deduplicated.append(dict(rule))
    return deduplicated


__all__ = [
    "CandidateSourceContractPolicy",
    "candidate_source_contract_policy",
    "concrete_identifier_roles_by_type",
    "concrete_resolution_contracts_by_type",
    "hard_identifier_conflicts_by_pair",
    "pair_hard_identifier_namespaces",
    "pair_allows_probabilistic_scoring",
    "pair_property_conflict_rules",
    "pair_source_asset_conflict_identifier_namespaces",
    "property_conflicts_by_pair",
    "wildcard_blocking_identifier_namespaces",
    "wildcard_blocking_property_rules",
    "wildcard_uses_concrete_source_contracts",
    "wildcard_weak_identifier_namespaces",
]
