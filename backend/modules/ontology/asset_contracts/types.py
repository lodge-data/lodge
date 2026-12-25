"""Shared types for ontology asset contracts."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Literal

OntologyContractMode = Literal["disabled", "entities_only", "entities_and_relationships"]
ContractComponentStatus = Literal[
    "configured",
    "disabled",
    "missing",
    "stale",
    "needs_review",
    "blocked",
]

CONTRACT_MODE_DISABLED: OntologyContractMode = "disabled"
CONTRACT_MODE_ENTITIES_ONLY: OntologyContractMode = "entities_only"
CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS: OntologyContractMode = "entities_and_relationships"

_BLOCKING_STATUSES = frozenset({"missing", "stale", "blocked", "needs_review"})
_CONTRACT_MODE_METADATA_KEY = "ontology_contract_mode"
CONTRACT_ALLOWED_ENTITY_TYPES_METADATA_KEY = "allowed_entity_types"
CONTRACT_ALLOWED_RELATIONSHIP_TYPES_METADATA_KEY = "allowed_relationship_types"
ENTITY_RESOLUTION_CONTRACT_WILDCARD = "*"
TABULAR_ENTITY_PROJECTION_MODE_METADATA_KEY = "tabular_entity_projection_mode"
TABULAR_ENTITY_PROJECTION_MODE_AGENT_ROWS = "agent_rows"


@dataclass(frozen=True)
class OntologyContractComponent:
    key: str
    required: bool
    status: ContractComponentStatus
    reason: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "required": self.required,
            "status": self.status,
            "reason": self.reason,
        }


@dataclass(frozen=True)
class EffectiveEntityResolutionContract:
    entity_type_name: str
    contract_id: uuid.UUID
    version: int
    strategy: str
    hard_identifier_namespaces: tuple[str, ...]
    weak_identifier_namespaces: tuple[str, ...]
    auto_apply_confidence: float
    review_mode: str
    source: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity_type_name": self.entity_type_name,
            "contract_id": str(self.contract_id),
            "version": self.version,
            "strategy": self.strategy,
            "hard_identifier_namespaces": list(self.hard_identifier_namespaces),
            "weak_identifier_namespaces": list(self.weak_identifier_namespaces),
            "auto_apply_confidence": self.auto_apply_confidence,
            "review_mode": self.review_mode,
            "source": self.source,
        }


@dataclass(frozen=True)
class OntologyAssetContract:
    source_asset_kind: str
    source_asset_id: uuid.UUID
    target_asset_key: str
    mode: OntologyContractMode
    components: tuple[OntologyContractComponent, ...]
    emitted_entity_types: tuple[str, ...] = ()
    resolution_contracts: dict[str, EffectiveEntityResolutionContract] | None = None
    relationship_projectors: tuple[str, ...] = ()
    inferred_relationship_type_ids: tuple[uuid.UUID, ...] = ()
    allowed_entity_types: tuple[str, ...] = ()
    allowed_relationship_types: tuple[str, ...] = ()

    @property
    def blocking_errors(self) -> tuple[str, ...]:
        return tuple(
            component.reason
            for component in self.components
            if component.required and component.status in _BLOCKING_STATUSES
        )

    @property
    def status(self) -> str:
        if self.mode == CONTRACT_MODE_DISABLED:
            return "disabled"
        if self.blocking_errors:
            return "contract_incomplete"
        return "ready"

    def to_dict(self) -> dict[str, Any]:
        return {
            "source_asset_kind": self.source_asset_kind,
            "source_asset_id": str(self.source_asset_id),
            "target_asset_key": self.target_asset_key,
            "mode": self.mode,
            "status": self.status,
            "components": [component.to_dict() for component in self.components],
            "emitted_entity_types": list(self.emitted_entity_types),
            "resolution_contracts": {
                key: contract.to_dict()
                for key, contract in (self.resolution_contracts or {}).items()
            },
            "relationship_projectors": list(self.relationship_projectors),
            "inferred_relationship_type_ids": [
                str(type_id) for type_id in self.inferred_relationship_type_ids
            ],
            "allowed_entity_types": list(self.allowed_entity_types),
            "allowed_relationship_types": list(self.allowed_relationship_types),
            "blocking_errors": list(self.blocking_errors),
        }


__all__ = [
    "CONTRACT_MODE_DISABLED",
    "CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS",
    "CONTRACT_MODE_ENTITIES_ONLY",
    "CONTRACT_ALLOWED_ENTITY_TYPES_METADATA_KEY",
    "CONTRACT_ALLOWED_RELATIONSHIP_TYPES_METADATA_KEY",
    "ENTITY_RESOLUTION_CONTRACT_WILDCARD",
    "TABULAR_ENTITY_PROJECTION_MODE_AGENT_ROWS",
    "TABULAR_ENTITY_PROJECTION_MODE_METADATA_KEY",
    "ContractComponentStatus",
    "EffectiveEntityResolutionContract",
    "OntologyAssetContract",
    "OntologyContractComponent",
    "OntologyContractMode",
]
