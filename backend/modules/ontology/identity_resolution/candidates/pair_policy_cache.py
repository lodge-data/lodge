"""Per-endpoint-type policy derivation for probabilistic candidate batches."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

from backend.modules.ontology.identity_resolution.candidates.claim_conflicts import (
    _hard_identifier_conflicts,
)
from backend.modules.ontology.identity_resolution.candidates.property_conflicts import (
    conflicting_property_paths,
)
from backend.modules.ontology.identity_resolution.candidates.source_contract_policy import (
    pair_allows_probabilistic_scoring,
    pair_hard_identifier_namespaces,
    pair_property_conflict_rules,
    pair_source_asset_conflict_identifier_namespaces,
)

EndpointTypes = tuple[str, str]


@dataclass
class PairPolicyCache:
    """Cache contract-derived rules once for each endpoint-type pairing."""

    contract: Any
    roles_by_type: dict[str, dict[str, str]]
    source_asset_conflicts_by_type: dict[str, set[str]]
    strategies_by_type: dict[str, str]
    property_rules_by_type: dict[str, list[dict[str, Any]]]
    _hard_namespaces: dict[EndpointTypes, set[str]] = field(default_factory=dict)
    _source_asset_namespaces: dict[EndpointTypes, set[str]] = field(default_factory=dict)
    _property_rules: dict[EndpointTypes, list[dict[str, Any]]] = field(default_factory=dict)
    _scoreable: dict[EndpointTypes, bool] = field(default_factory=dict)

    def hard_identifier_namespaces(self, endpoint_types: EndpointTypes) -> set[str]:
        if endpoint_types not in self._hard_namespaces:
            self._hard_namespaces[endpoint_types] = pair_hard_identifier_namespaces(
                contract=self.contract,
                left_entity_type=endpoint_types[0],
                right_entity_type=endpoint_types[1],
                roles_by_type=self.roles_by_type,
            )
        return self._hard_namespaces[endpoint_types]

    def source_asset_namespaces(self, endpoint_types: EndpointTypes) -> set[str]:
        if endpoint_types not in self._source_asset_namespaces:
            self._source_asset_namespaces[endpoint_types] = (
                pair_source_asset_conflict_identifier_namespaces(
                    contract=self.contract,
                    left_entity_type=endpoint_types[0],
                    right_entity_type=endpoint_types[1],
                    scopes_by_type=self.source_asset_conflicts_by_type,
                )
            )
        return self._source_asset_namespaces[endpoint_types]

    def property_rules(self, endpoint_types: EndpointTypes) -> list[dict[str, Any]]:
        if endpoint_types not in self._property_rules:
            self._property_rules[endpoint_types] = pair_property_conflict_rules(
                contract=self.contract,
                left_entity_type=endpoint_types[0],
                right_entity_type=endpoint_types[1],
                rules_by_type=self.property_rules_by_type,
            )
        return self._property_rules[endpoint_types]

    def allows_scoring(self, endpoint_types: EndpointTypes) -> bool:
        if endpoint_types not in self._scoreable:
            self._scoreable[endpoint_types] = pair_allows_probabilistic_scoring(
                contract=self.contract,
                left_entity_type=endpoint_types[0],
                right_entity_type=endpoint_types[1],
                strategies_by_type=self.strategies_by_type,
            )
        return self._scoreable[endpoint_types]

    def scoreable_pair_keys(
        self,
        pair_keys: set[str],
        entity_lookup: dict[uuid.UUID, Any],
    ) -> set[str]:
        return {
            key
            for key in pair_keys
            if self.allows_scoring(self._endpoint_types(key, entity_lookup))
        }

    def hard_identifier_conflicts_by_pair(
        self,
        pair_keys: set[str],
        entity_lookup: dict[uuid.UUID, Any],
        claims_by_entity: dict[uuid.UUID, list[Any]],
    ) -> dict[str, list[dict[str, Any]]]:
        conflicts_by_key: dict[str, list[dict[str, Any]]] = {}
        for key in pair_keys:
            left_id, right_id = self._entity_ids(key)
            endpoint_types = (
                entity_lookup[left_id].entity_type,
                entity_lookup[right_id].entity_type,
            )
            conflicts = _hard_identifier_conflicts(
                left_id,
                right_id,
                hard_namespaces=self.hard_identifier_namespaces(endpoint_types),
                source_asset_namespaces=self.source_asset_namespaces(endpoint_types),
                claims_by_entity=claims_by_entity,
            )
            if conflicts:
                conflicts_by_key[key] = conflicts
        return conflicts_by_key

    def property_conflicts_by_pair(
        self,
        pair_keys: set[str],
        entity_lookup: dict[uuid.UUID, Any],
    ) -> dict[str, list[str]]:
        conflicts_by_key: dict[str, list[str]] = {}
        for key in pair_keys:
            left_id, right_id = self._entity_ids(key)
            left = entity_lookup[left_id]
            right = entity_lookup[right_id]
            conflicts = conflicting_property_paths(
                left.properties,
                right.properties,
                rules=self.property_rules((left.entity_type, right.entity_type)),
            )
            if conflicts:
                conflicts_by_key[key] = conflicts
        return conflicts_by_key

    @classmethod
    def _endpoint_types(
        cls,
        key: str,
        entity_lookup: dict[uuid.UUID, Any],
    ) -> EndpointTypes:
        left_id, right_id = cls._entity_ids(key)
        return entity_lookup[left_id].entity_type, entity_lookup[right_id].entity_type

    @staticmethod
    def _entity_ids(key: str) -> tuple[uuid.UUID, uuid.UUID]:
        left, right = key.split(":")
        return uuid.UUID(left), uuid.UUID(right)
