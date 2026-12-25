"""Contracts for source-defined semantic fact-lift projection."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

from backend.modules.ontology.tabular_mapping.common import _NAME_RE, _json_safe

SEMANTIC_FACT_LIFTS_CONFIG_KEY = "semantic_fact_lifts"
ROLE_DIRECTION_OUTGOING = "outgoing"
ROLE_DIRECTION_INCOMING = "incoming"
ROLE_DIRECTIONS = frozenset({ROLE_DIRECTION_OUTGOING, ROLE_DIRECTION_INCOMING})


class SemanticFactLiftConfigError(ValueError):
    """Raised when a source-defined fact-lift contract is invalid."""


@dataclass(frozen=True)
class SemanticFactLiftRoleSpec:
    name: str
    relationship_type: str
    direction: str = ROLE_DIRECTION_OUTGOING
    entity_type: str | None = None


@dataclass(frozen=True)
class SemanticFactLiftRelationshipSpec:
    relationship_type: str
    from_role: str
    to_role: str
    allow_self_relationship: bool = False
    from_entity_type: str | None = None
    to_entity_type: str | None = None
    properties: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class SemanticFactLiftPropertyMapping:
    property: str
    source_property: str


@dataclass(frozen=True)
class SemanticFactLiftSpec:
    key: str
    fact_entity_type: str
    endpoint_roles: dict[str, SemanticFactLiftRoleSpec]
    relationships: tuple[SemanticFactLiftRelationshipSpec, ...]
    fact_property_mappings: tuple[SemanticFactLiftPropertyMapping, ...] = ()


def compile_semantic_fact_lift_specs(
    mapping_config: Mapping[str, Any],
    *,
    default_fact_entity_type: str,
    relationship_type_exists: Callable[[str], bool] | None = None,
) -> list[SemanticFactLiftSpec]:
    """Validate and normalize source-defined semantic fact-lift contracts."""

    raw_lifts = mapping_config.get(SEMANTIC_FACT_LIFTS_CONFIG_KEY) or []
    if not isinstance(raw_lifts, list):
        raise SemanticFactLiftConfigError(f"{SEMANTIC_FACT_LIFTS_CONFIG_KEY} must be a list.")
    specs: list[SemanticFactLiftSpec] = []
    for lift_index, raw_lift in enumerate(raw_lifts):
        if not isinstance(raw_lift, Mapping):
            raise SemanticFactLiftConfigError(
                f"{SEMANTIC_FACT_LIFTS_CONFIG_KEY}[{lift_index}] must be an object."
            )
        specs.append(
            _compile_lift_spec(
                raw_lift,
                lift_index=lift_index,
                default_fact_entity_type=default_fact_entity_type,
                relationship_type_exists=relationship_type_exists,
            )
        )
    return specs


def _compile_lift_spec(
    raw_lift: Mapping[str, Any],
    *,
    lift_index: int,
    default_fact_entity_type: str,
    relationship_type_exists: Callable[[str], bool] | None,
) -> SemanticFactLiftSpec:
    label = f"{SEMANTIC_FACT_LIFTS_CONFIG_KEY}[{lift_index}]"
    fact_entity_type = _optional_name(raw_lift.get("fact_entity_type"), f"{label}.fact_entity_type")
    if fact_entity_type and fact_entity_type != default_fact_entity_type:
        raise SemanticFactLiftConfigError(
            f"{label}.fact_entity_type must match this mapping's entity_type."
        )
    fact_entity_type = fact_entity_type or default_fact_entity_type
    raw_roles = raw_lift.get("endpoint_roles")
    if not isinstance(raw_roles, Mapping) or not raw_roles:
        raise SemanticFactLiftConfigError(f"{label}.endpoint_roles must be a nonempty object.")
    roles: dict[str, SemanticFactLiftRoleSpec] = {}
    for role_name, role_payload in raw_roles.items():
        role_key = _required_name(role_name, f"{label}.endpoint_roles role")
        if not isinstance(role_payload, Mapping):
            raise SemanticFactLiftConfigError(
                f"{label}.endpoint_roles.{role_key} must be an object."
            )
        relationship_type = _required_name(
            role_payload.get("relationship_type"),
            f"{label}.endpoint_roles.{role_key}.relationship_type",
        )
        _assert_relationship_type_exists(
            relationship_type,
            f"{label}.endpoint_roles.{role_key}.relationship_type",
            relationship_type_exists,
        )
        direction = str(role_payload.get("direction") or ROLE_DIRECTION_OUTGOING).strip()
        if direction not in ROLE_DIRECTIONS:
            raise SemanticFactLiftConfigError(
                f"{label}.endpoint_roles.{role_key}.direction must be one of "
                f"{sorted(ROLE_DIRECTIONS)}."
            )
        roles[role_key] = SemanticFactLiftRoleSpec(
            name=role_key,
            relationship_type=relationship_type,
            direction=direction,
            entity_type=_optional_name(
                role_payload.get("entity_type"),
                f"{label}.endpoint_roles.{role_key}.entity_type",
            ),
        )
    relationships = _compile_relationship_specs(
        raw_lift,
        label=label,
        roles=roles,
        relationship_type_exists=relationship_type_exists,
    )
    explicit_key = _optional_name(raw_lift.get("key"), f"{label}.key")
    return SemanticFactLiftSpec(
        key=explicit_key or _stable_lift_key(raw_lift),
        fact_entity_type=fact_entity_type,
        endpoint_roles=roles,
        relationships=tuple(relationships),
        fact_property_mappings=tuple(_compile_property_mappings(raw_lift, label=label)),
    )


def _compile_relationship_specs(
    raw_lift: Mapping[str, Any],
    *,
    label: str,
    roles: Mapping[str, SemanticFactLiftRoleSpec],
    relationship_type_exists: Callable[[str], bool] | None,
) -> list[SemanticFactLiftRelationshipSpec]:
    raw_relationships = raw_lift.get("relationships")
    if not isinstance(raw_relationships, list) or not raw_relationships:
        raise SemanticFactLiftConfigError(f"{label}.relationships must be a nonempty list.")
    relationships: list[SemanticFactLiftRelationshipSpec] = []
    for rel_index, raw_relationship in enumerate(raw_relationships):
        rel_label = f"{label}.relationships[{rel_index}]"
        if not isinstance(raw_relationship, Mapping):
            raise SemanticFactLiftConfigError(f"{rel_label} must be an object.")
        relationship_type = _required_name(
            raw_relationship.get("relationship_type"),
            f"{rel_label}.relationship_type",
        )
        _assert_relationship_type_exists(
            relationship_type,
            f"{rel_label}.relationship_type",
            relationship_type_exists,
        )
        from_role = _required_role(
            raw_relationship.get("from_role"),
            roles,
            f"{rel_label}.from_role",
        )
        to_role = _required_role(raw_relationship.get("to_role"), roles, f"{rel_label}.to_role")
        properties = raw_relationship.get("properties") or {}
        if not isinstance(properties, Mapping):
            raise SemanticFactLiftConfigError(f"{rel_label}.properties must be an object.")
        relationships.append(
            SemanticFactLiftRelationshipSpec(
                relationship_type=relationship_type,
                from_role=from_role,
                to_role=to_role,
                allow_self_relationship=bool(
                    raw_relationship.get("allow_self_relationship") is True
                ),
                from_entity_type=_optional_name(
                    raw_relationship.get("from_entity_type"),
                    f"{rel_label}.from_entity_type",
                ),
                to_entity_type=_optional_name(
                    raw_relationship.get("to_entity_type"),
                    f"{rel_label}.to_entity_type",
                ),
                properties={str(key): _json_safe(value) for key, value in properties.items()},
            )
        )
    return relationships


def _compile_property_mappings(
    raw_lift: Mapping[str, Any],
    *,
    label: str,
) -> list[SemanticFactLiftPropertyMapping]:
    raw_mappings = raw_lift.get("fact_property_mappings") or []
    if not isinstance(raw_mappings, list):
        raise SemanticFactLiftConfigError(f"{label}.fact_property_mappings must be a list.")
    mappings: list[SemanticFactLiftPropertyMapping] = []
    for index, raw_mapping in enumerate(raw_mappings):
        mapping_label = f"{label}.fact_property_mappings[{index}]"
        if not isinstance(raw_mapping, Mapping):
            raise SemanticFactLiftConfigError(f"{mapping_label} must be an object.")
        mappings.append(
            SemanticFactLiftPropertyMapping(
                property=_required_name(raw_mapping.get("property"), f"{mapping_label}.property"),
                source_property=_required_name(
                    raw_mapping.get("source_property") or raw_mapping.get("source"),
                    f"{mapping_label}.source_property",
                ),
            )
        )
    return mappings


def _assert_relationship_type_exists(
    relationship_type: str,
    label: str,
    relationship_type_exists: Callable[[str], bool] | None,
) -> None:
    if relationship_type_exists is not None and not relationship_type_exists(relationship_type):
        raise SemanticFactLiftConfigError(
            f"{label} {relationship_type!r} does not exist in this project ontology registry."
        )


def _required_role(
    value: Any,
    roles: Mapping[str, SemanticFactLiftRoleSpec],
    label: str,
) -> str:
    role = _required_name(value, label)
    if role not in roles:
        raise SemanticFactLiftConfigError(f"{label} references unknown endpoint role {role!r}.")
    return role


def _required_name(value: Any, label: str) -> str:
    name = str(value or "").strip()
    if not _NAME_RE.match(name):
        raise SemanticFactLiftConfigError(
            f"{label} {name!r} must be lowercase snake_case and at most 64 chars."
        )
    return name


def _optional_name(value: Any, label: str) -> str | None:
    if value in (None, ""):
        return None
    return _required_name(value, label)


def _stable_lift_key(raw_lift: Mapping[str, Any]) -> str:
    raw = json.dumps(dict(raw_lift), sort_keys=True, separators=(",", ":"), default=str)
    return f"lift_{hashlib.sha256(raw.encode('utf-8')).hexdigest()[:16]}"


__all__ = [
    "ROLE_DIRECTION_INCOMING",
    "ROLE_DIRECTION_OUTGOING",
    "ROLE_DIRECTIONS",
    "SEMANTIC_FACT_LIFTS_CONFIG_KEY",
    "SemanticFactLiftConfigError",
    "SemanticFactLiftPropertyMapping",
    "SemanticFactLiftRelationshipSpec",
    "SemanticFactLiftRoleSpec",
    "SemanticFactLiftSpec",
    "compile_semantic_fact_lift_specs",
]
