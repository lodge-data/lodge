"""Identifier-role resolution and composite-key config normalization."""

from __future__ import annotations

import uuid
from typing import Any, Iterable

from backend.modules.ontology.identity_resolution.types_constants import (
    COMPOSITE_KEY_COMPONENT_KINDS,
    COMPOSITE_KEY_ROLE_ENTITY_UNIQUE,
    COMPOSITE_KEY_ROLES,
    COMPOSITE_KEY_SCOPE_PROJECT,
    COMPOSITE_KEY_SCOPE_SOURCE_ASSET,
    COMPOSITE_KEY_SCOPES,
    IDENTIFIER_CONFLICT_SCOPE_SOURCE_ASSET,
    IDENTIFIER_CONFLICT_SCOPES,
    IDENTIFIER_ROLE_ENTITY_UNIQUE,
    IDENTIFIER_ROLE_WEAK_SIGNAL,
    IDENTIFIER_ROLES,
    MAX_COMPOSITE_KEY_COMPONENTS,
    MAX_COMPOSITE_KEY_PATH_DEPTH,
    MAX_COMPOSITE_KEY_PATH_SEGMENT_LENGTH,
    MAX_COMPOSITE_KEYS_PER_CONTRACT,
    MAX_RELATED_ENTITY_KEYS_PER_CONTRACT,
    MAX_SOURCE_DEFINED_COMPOSITE_KEYS_PER_CONTRACT,
    InvalidIdentityNamespaceError,
    InvalidResolutionContractError,
    _normalize_key,
)
from backend.modules.ontology.identity_resolution.types_identifiers import (
    _dedupe_namespace_list,
    normalize_namespace_name,
)


def identifier_roles_for_contract(contract: Any) -> dict[str, str]:
    """Return namespace roles, preserving legacy hard/weak fields as defaults."""

    roles: dict[str, str] = {
        namespace: IDENTIFIER_ROLE_ENTITY_UNIQUE
        for namespace in _dedupe_namespace_list(
            getattr(contract, "hard_identifier_namespaces", []) or []
        )
    }
    for namespace in _dedupe_namespace_list(
        getattr(contract, "weak_identifier_namespaces", []) or []
    ):
        roles.setdefault(namespace, IDENTIFIER_ROLE_WEAK_SIGNAL)

    config = getattr(contract, "identifier_role_config", None) or {}
    for item in _iter_identifier_role_entries(config):
        roles[item["namespace"]] = item["role"]
    return roles


def entity_unique_identifier_namespaces(contract: Any) -> set[str]:
    return {
        namespace
        for namespace, role in identifier_roles_for_contract(contract).items()
        if role == IDENTIFIER_ROLE_ENTITY_UNIQUE
    }


def weak_signal_identifier_namespaces(contract: Any) -> set[str]:
    return {
        namespace
        for namespace, role in identifier_roles_for_contract(contract).items()
        if role == IDENTIFIER_ROLE_WEAK_SIGNAL
    }


def source_asset_conflict_identifier_namespaces(contract: Any) -> set[str]:
    """Return weak identifiers that cannot disagree within one source asset."""

    config = getattr(contract, "identifier_role_config", None) or {}
    return {
        item["namespace"]
        for item in _iter_identifier_role_entries(config)
        if item.get("conflict_scope") == IDENTIFIER_CONFLICT_SCOPE_SOURCE_ASSET
    }


def entity_unique_composite_key_specs(contract: Any) -> list[dict[str, Any]]:
    config = normalize_composite_key_config(getattr(contract, "composite_key_config", {}) or {})
    return [
        spec
        for spec in config.get("keys", [])
        if spec.get("role") == COMPOSITE_KEY_ROLE_ENTITY_UNIQUE
    ]


def normalize_identifier_role_config(config: dict[str, Any] | None) -> dict[str, Any]:
    if config is not None and not isinstance(config, dict):
        raise InvalidResolutionContractError("identifier_role_config must be an object")
    items = list(_iter_identifier_role_entries(config or {}))
    return {"namespaces": items} if items else {}


#: The documented shape, quoted in every composite-key validation error so the
#: caller can correct the request from the error alone.
COMPOSITE_KEY_CONFIG_SHAPE = (
    'Expected composite_key_config shape: {"keys": [{"name": "email_and_name", '
    '"scope": "project", "components": [{"kind": "identifier", "namespace": "email"}, '
    '{"kind": "property", "path": "full_name"}]}]}. Component kinds: identifier '
    "(needs namespace), property (needs path: a dotted string or list of keys into entity "
    "properties; optional allow_blank), source_locator (needs path into the source row "
    "locator), source_asset_kind, source_asset_id, source_materialization_id, related_entity "
    "(needs relationship_type: the one record this one links to by that relationship). scope "
    "'project' matches entities across every source; 'source_asset' matches only within "
    "one source table. Omitted scope is 'project' unless a component is source_asset_id, "
    "source_materialization_id or source_locator."
)
_COMPOSITE_KEY_FIELDS = frozenset({"name", "role", "scope", "components", "source"})
_COMPOSITE_COMPONENT_FIELDS = frozenset(
    {"kind", "namespace", "path", "allow_blank", "relationship_type"}
)
#: Components whose value differs per source, so a key holding one can only
#: ever match entities that came from the same source.
SOURCE_CONFINING_COMPONENT_KINDS = frozenset(
    {"source_asset_id", "source_materialization_id", "source_locator"}
)
#: The component whose value is the record this one links to.
RELATED_ENTITY_COMPONENT_KIND = "related_entity"


def composite_key_error(message: str) -> InvalidResolutionContractError:
    return InvalidResolutionContractError(f"{message}. {COMPOSITE_KEY_CONFIG_SHAPE}")


def normalize_composite_key_config(config: dict[str, Any] | None) -> dict[str, Any]:
    if config is not None and not isinstance(config, dict):
        raise composite_key_error("composite_key_config must be an object")
    raw = config or {}
    unknown_top_level = sorted(set(raw) - {"keys"})
    if unknown_top_level:
        raise composite_key_error(
            f"composite_key_config has unknown fields {unknown_top_level}; "
            "it holds only a keys list"
        )
    raw_keys = raw.get("keys", [])
    if not isinstance(raw_keys, list):
        raise composite_key_error("composite_key_config.keys must be a list")
    source_defined = sum(1 for item in raw_keys if _is_source_defined_key(item))
    if len(raw_keys) - source_defined > MAX_COMPOSITE_KEYS_PER_CONTRACT:
        raise InvalidResolutionContractError(
            f"composite_key_config.keys cannot exceed {MAX_COMPOSITE_KEYS_PER_CONTRACT}"
            " declared keys"
        )
    if source_defined > MAX_SOURCE_DEFINED_COMPOSITE_KEYS_PER_CONTRACT:
        raise InvalidResolutionContractError(
            "composite_key_config.keys cannot exceed "
            f"{MAX_SOURCE_DEFINED_COMPOSITE_KEYS_PER_CONTRACT} source-defined keys"
        )
    keys: list[dict[str, Any]] = []
    seen_names: set[str] = set()
    for index, item in enumerate(raw_keys):
        key = _normalize_composite_key(item, index=index)
        if key["name"] in seen_names:
            raise composite_key_error(f"duplicate composite key name: {key['name']!r}")
        seen_names.add(key["name"])
        keys.append(key)
    if sum(1 for key in keys if related_entity_relationship(key)) > (
        MAX_RELATED_ENTITY_KEYS_PER_CONTRACT
    ):
        raise composite_key_error(
            f"composite_key_config.keys cannot exceed {MAX_RELATED_ENTITY_KEYS_PER_CONTRACT} "
            "keys with a related_entity component"
        )
    return {"keys": keys} if keys else {}


def related_entity_relationship(spec: dict[str, Any]) -> str | None:
    """The relationship a normalized key's ``related_entity`` component follows, if it has one."""

    return next(
        (
            str(component["relationship_type"])
            for component in spec["components"]
            if component["kind"] == RELATED_ENTITY_COMPONENT_KIND
        ),
        None,
    )


def _normalize_composite_key(item: Any, *, index: int) -> dict[str, Any]:
    if not isinstance(item, dict):
        raise composite_key_error(f"composite_key_config.keys[{index}] must be an object")
    name = _normalize_key(str(item.get("name") or f"composite_key_{index + 1}"))
    if not name:
        raise composite_key_error(f"composite_key_config.keys[{index}].name is required")
    unknown = sorted(set(item) - _COMPOSITE_KEY_FIELDS)
    if unknown:
        hint = (
            " (columns is the tabular mapping form; a contract key lists components)"
            if "columns" in unknown or "fields" in unknown
            else ""
        )
        raise composite_key_error(
            f"composite key {name!r} has unknown fields {unknown}{hint}; allowed fields "
            f"are {sorted(_COMPOSITE_KEY_FIELDS)}"
        )
    role = _normalize_key(str(item.get("role") or COMPOSITE_KEY_ROLE_ENTITY_UNIQUE))
    if role not in COMPOSITE_KEY_ROLES:
        raise composite_key_error(
            f"composite key {name!r} role {role!r} is unknown; use one of "
            f"{sorted(COMPOSITE_KEY_ROLES)}"
        )
    raw_components = item.get("components")
    if not isinstance(raw_components, list) or not raw_components:
        raise composite_key_error(f"composite key {name!r} requires a non-empty components list")
    components = [
        _normalize_composite_component(component, key_name=name, index=position)
        for position, component in enumerate(raw_components)
    ]
    if sum(component["kind"] == RELATED_ENTITY_COMPONENT_KIND for component in components) > 1:
        raise composite_key_error(
            f"composite key {name!r} can hold only one related_entity component"
        )
    scope = _composite_key_scope(item.get("scope"), components=components, key_name=name)
    if scope == COMPOSITE_KEY_SCOPE_SOURCE_ASSET:
        # A source-asset key matches only within one source, and that is enforced
        # by its value: source_asset_id is part of the key, so equal business
        # values in two tables never collide. Without it the label would claim a
        # confinement the matching SQL does not apply.
        if not any(component["kind"] == "source_asset_id" for component in components):
            components = [{"kind": "source_asset_id"}, *components]
        if len(components) < 2:
            raise composite_key_error(
                f"composite key {name!r} has scope 'source_asset' but no component of its "
                "own besides source_asset_id"
            )
    if len(components) > MAX_COMPOSITE_KEY_COMPONENTS:
        raise composite_key_error(
            f"composite key {name!r} cannot exceed {MAX_COMPOSITE_KEY_COMPONENTS} components"
            + (
                " (scope 'source_asset' adds source_asset_id as one of them)"
                if scope == COMPOSITE_KEY_SCOPE_SOURCE_ASSET
                else ""
            )
        )
    return {
        "name": name,
        "role": role,
        "scope": scope,
        "components": components,
        "source": item.get("source") if isinstance(item.get("source"), dict) else {},
    }


def _composite_key_scope(raw_scope: Any, *, components: list[dict[str, Any]], key_name: str) -> str:
    """The stated scope, or the one the components imply when none is stated.

    A key built only from values every source can carry (identifiers and entity
    properties) means the same thing in every table, so it matches across
    sources. A key holding a per-source value can never match across sources,
    so it is labelled for what it does.
    """

    if raw_scope is None or str(raw_scope).strip() == "":
        if any(component["kind"] in SOURCE_CONFINING_COMPONENT_KINDS for component in components):
            return COMPOSITE_KEY_SCOPE_SOURCE_ASSET
        return COMPOSITE_KEY_SCOPE_PROJECT
    scope = _normalize_key(str(raw_scope))
    if scope not in COMPOSITE_KEY_SCOPES:
        raise composite_key_error(
            f"composite key {key_name!r} scope {scope!r} is unknown; use one of "
            f"{sorted(COMPOSITE_KEY_SCOPES)}"
        )
    return scope


def source_confining_component_kinds(spec: dict[str, Any]) -> list[str]:
    """The kinds of a key's components whose value differs per source."""

    return sorted(
        {
            str(component.get("kind"))
            for component in spec.get("components") or []
            if str(component.get("kind") or "") in SOURCE_CONFINING_COMPONENT_KINDS
        }
    )


def composite_key_matches_across_sources(spec: dict[str, Any]) -> bool:
    """Whether equal key values in two different sources can ever pair.

    Decided by what the matching actually does, not the label: a source-scoped
    key carries source_asset_id (and a tabular one is also confined by its SQL
    predicate), and any source-confining component confines a key whatever its
    scope says.
    """

    if _normalize_key(str(spec.get("scope") or "")) != COMPOSITE_KEY_SCOPE_PROJECT:
        return False
    return not source_confining_component_kinds(spec)


def related_entity_key_specs(contract: Any) -> list[dict[str, Any]]:
    """The contract's keys that compare the records an entity links to."""

    return [
        spec
        for spec in entity_unique_composite_key_specs(contract)
        if related_entity_relationship(spec)
    ]


def _is_source_defined_key(item: Any) -> bool:
    """A key compiled from a tabular mapping and confined to that mapping's rows.

    Only such a key is counted against the source-defined allowance: its scan is
    restricted to one ``source_asset_id`` (see ``composite_keys.composite_key_scope``), so its
    cost follows that table and not the entity type. A project-scoped key, or one
    without a UUID datatable and mapping, scans the whole entity type and counts
    as declared, whatever its ``source`` says.
    """

    if not isinstance(item, dict):
        return False
    if _normalize_key(str(item.get("scope") or "")) == COMPOSITE_KEY_SCOPE_PROJECT:
        return False
    source = item.get("source")
    if not isinstance(source, dict) or source.get("kind") != "tabular_mapping":
        return False
    return _is_uuid(source.get("datatable_id")) and _is_uuid(source.get("mapping_id"))


def _is_uuid(value: Any) -> bool:
    try:
        uuid.UUID(str(value))
    except (TypeError, ValueError):
        return False
    return value is not None


def _iter_identifier_role_entries(config: dict[str, Any]) -> Iterable[dict[str, str]]:
    raw_items: Any
    if not isinstance(config, dict):
        raise InvalidResolutionContractError("identifier_role_config must be an object")
    if isinstance(config.get("namespaces"), list):
        raw_items = config["namespaces"]
    elif isinstance(config, dict):
        raw_items = [
            {"namespace": namespace, **(value if isinstance(value, dict) else {"role": value})}
            for namespace, value in config.items()
            if namespace != "namespaces"
        ]
    else:
        raw_items = []
    for item in raw_items:
        if not isinstance(item, dict):
            raise InvalidResolutionContractError("identifier role entries must be objects")
        namespace = normalize_namespace_name(str(item.get("namespace") or ""))
        role = _normalize_key(str(item.get("role") or ""))
        if role not in IDENTIFIER_ROLES:
            raise InvalidResolutionContractError(f"unknown identifier role: {role!r}")
        normalized = {"namespace": namespace, "role": role}
        raw_conflict_scope = item.get("conflict_scope")
        if raw_conflict_scope is not None:
            conflict_scope = _normalize_key(str(raw_conflict_scope))
            if conflict_scope not in IDENTIFIER_CONFLICT_SCOPES:
                raise InvalidResolutionContractError(
                    f"identifier conflict_scope must be one of {sorted(IDENTIFIER_CONFLICT_SCOPES)}"
                )
            normalized["conflict_scope"] = conflict_scope
        yield normalized


def _normalize_composite_component(component: Any, *, key_name: str, index: int) -> dict[str, Any]:
    where = f"composite key {key_name!r} components[{index}]"
    if not isinstance(component, dict):
        raise composite_key_error(f"{where} must be an object")
    kind = _normalize_key(str(component.get("kind") or ""))
    if kind not in COMPOSITE_KEY_COMPONENT_KINDS:
        raise composite_key_error(
            f"{where} kind {kind!r} is unknown; use one of {list(COMPOSITE_KEY_COMPONENT_KINDS)}"
        )
    unknown = sorted(set(component) - _COMPOSITE_COMPONENT_FIELDS)
    if unknown:
        raise composite_key_error(
            f"{where} has unknown fields {unknown}; allowed fields are "
            f"{sorted(_COMPOSITE_COMPONENT_FIELDS)}"
        )
    normalized: dict[str, Any] = {"kind": kind}
    if kind == "identifier":
        raw_namespace = str(component.get("namespace") or "").strip()
        if not raw_namespace:
            raise composite_key_error(f"{where} identifier component requires a namespace")
        try:
            normalized["namespace"] = normalize_namespace_name(raw_namespace)
        except InvalidIdentityNamespaceError as exc:
            raise composite_key_error(f"{where} namespace is invalid: {exc}") from exc
        return normalized
    if kind in {"property", "source_locator"}:
        raw_path = component.get("path")
        if isinstance(raw_path, str):
            path = [segment for segment in raw_path.split(".") if segment]
        elif isinstance(raw_path, list):
            path = [str(segment) for segment in raw_path if str(segment)]
        else:
            path = []
        if not path:
            raise composite_key_error(
                f'{where} {kind} component requires a path, such as "full_name" or '
                '["address", "postal_code"]'
            )
        if len(path) > MAX_COMPOSITE_KEY_PATH_DEPTH:
            raise composite_key_error(
                f"{where} {kind} path cannot exceed {MAX_COMPOSITE_KEY_PATH_DEPTH} segments"
            )
        if any(len(segment) > MAX_COMPOSITE_KEY_PATH_SEGMENT_LENGTH for segment in path):
            raise composite_key_error(
                f"{where} {kind} path segment cannot exceed "
                f"{MAX_COMPOSITE_KEY_PATH_SEGMENT_LENGTH} characters"
            )
        normalized["path"] = path
        if component.get("allow_blank") is True:
            normalized["allow_blank"] = True
    if kind == RELATED_ENTITY_COMPONENT_KIND:
        relationship_type = str(component.get("relationship_type") or "").strip().lower()
        if not relationship_type:
            raise composite_key_error(
                f"{where} related_entity component requires a relationship_type"
            )
        normalized["relationship_type"] = relationship_type
    return normalized
