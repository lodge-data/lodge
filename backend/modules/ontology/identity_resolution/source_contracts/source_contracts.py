"""Compile source/mapping identity definitions into resolution contracts."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_STRATEGIES,
    RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
    RESOLUTION_STRATEGY_DISABLED,
    RESOLUTION_STRATEGY_QA_SAMPLE,
)
from backend.modules.ontology.identity_resolution.contracts import validate_resolution_contract
from backend.modules.ontology.identity_resolution.types import (
    COMPOSITE_KEY_SCOPE_PROJECT,
    COMPOSITE_KEY_SCOPE_SOURCE_ASSET,
    DEFAULT_IDENTITY_NAMESPACES,
    DEFAULT_SHARED_IDENTIFIER_UNSAFE_ENTITY_TYPES,
    IDENTIFIER_ROLE_COMPOSITE_COMPONENT,
    IDENTIFIER_ROLE_ENTITY_UNIQUE,
    IDENTIFIER_ROLE_WEAK_SIGNAL,
    IDENTIFIER_ROLES,
    InvalidIdentityNamespaceError,
    InvalidResolutionContractError,
    _normalize_key,
    normalize_composite_key_config,
    normalize_identifier_role_config,
    normalize_namespace_name,
)

SOURCE_IDENTITY_CONFIG_KEY = "identity_resolution"
DEFAULT_SOURCE_MAX_DUPLICATE_BLOCK_SIZE = 25

# Every key a mapping's ``identity_resolution`` may carry. ``repair_history``
# is written by Lodge's identity repairs, never by a caller.
SOURCE_IDENTITY_DEFINITION_KEYS = frozenset(
    {
        "activation_gates",
        "composite_from_identity_columns",
        "composite_keys",
        "default_scope",
        "enabled",
        "identifier_claims",
        "repair_history",
        "strategy",
    }
)
# Every key one ``identity_resolution.identifier_claims`` entry may carry.
IDENTIFIER_CLAIM_KEYS = frozenset(
    {
        "column",
        "confidence",
        "conflict_scope",
        "namespace",
        "role",
        "source_column",
        "use_as_composite_component",
    }
)


@dataclass(frozen=True)
class CompiledSourceIdentityContract:
    entity_type_name: str
    strategy: str
    hard_identifier_namespaces: list[str]
    weak_identifier_namespaces: list[str]
    identifier_role_config: dict[str, Any]
    composite_key_config: dict[str, Any]
    activation_gate_config: dict[str, Any]
    metadata_json: dict[str, Any]


def compile_tabular_source_identity_contract(
    *,
    mapping_config: dict[str, Any],
    mapping_id: uuid.UUID | None = None,
    datatable_id: uuid.UUID | None = None,
    schema_fingerprint: str | None = None,
) -> CompiledSourceIdentityContract | None:
    """Compile generic tabular mapping identity declarations.

    The accepted input is declarative mapping config: columns, namespace roles,
    composite keys, and gates. No source name or connector name is interpreted.
    """

    entity_type = _normalize_key(str(mapping_config.get("entity_type") or ""))
    identity_columns = _string_list(mapping_config.get("identity_columns"), "identity_columns")
    if not entity_type or not identity_columns:
        return None
    definition = mapping_config.get(SOURCE_IDENTITY_CONFIG_KEY)
    row_fact_default = is_row_or_fact_entity_type(entity_type)
    allow_blank_identity_values = bool(mapping_config.get("allow_blank_identity_values") is True)
    if definition is None:
        if row_fact_default:
            definition = {"composite_from_identity_columns": True}
        else:
            inferred_claims = _identifier_claims_from_identity_columns(identity_columns)
            definition = (
                {"identifier_claims": inferred_claims}
                if inferred_claims
                else {"composite_from_identity_columns": True}
            )
    if not isinstance(definition, dict):
        raise InvalidResolutionContractError("identity_resolution must be an object")
    if definition.get("enabled") is False:
        return None

    property_column_to_property = property_column_lookup(mapping_config)
    allowed_columns = set(identity_columns).union(property_column_to_property)
    identifier_claims = _identifier_claims(definition, allowed_columns=allowed_columns)
    claim_roles = {claim["role"] for claim in identifier_claims}
    if _claims_leave_no_identity(definition, claim_roles):
        # Claims add lookup keys; they do not replace the identity the mapping
        # already has. Keep the key its identity columns produce, as the
        # mapping editor does when a mapping gains its first claim.
        definition = {**definition, "composite_from_identity_columns": True}
    column_to_namespace = {
        claim["column"]: claim["namespace"]
        for claim in identifier_claims
        if claim.get("column") and claim.get("use_as_composite_component") is not False
    }
    identifier_role_config = _identifier_role_config(identifier_claims)
    composite_key_config = _composite_key_config(
        definition=definition,
        identity_columns=identity_columns,
        property_column_to_property=property_column_to_property,
        column_to_namespace=column_to_namespace,
        row_fact_default=row_fact_default,
        allow_blank_identity_values=allow_blank_identity_values,
        mapping_id=mapping_id,
        datatable_id=datatable_id,
        schema_fingerprint=schema_fingerprint,
    )
    if not identifier_role_config and not composite_key_config:
        return None

    declared_strategy = str(
        definition.get("strategy")
        or _default_source_strategy(
            identifier_role_config=identifier_role_config,
            composite_key_config=composite_key_config,
        )
    )
    strategy = (
        RESOLUTION_STRATEGY_DETERMINISTIC_ONLY
        if declared_strategy == RESOLUTION_STRATEGY_DISABLED and composite_key_config
        else declared_strategy
    )
    if strategy not in RESOLUTION_STRATEGIES:
        raise InvalidResolutionContractError(f"unknown resolution strategy: {strategy!r}")
    if (
        strategy == RESOLUTION_STRATEGY_DETERMINISTIC_ONLY
        and not composite_key_config
        and IDENTIFIER_ROLE_ENTITY_UNIQUE not in claim_roles
    ):
        raise InvalidResolutionContractError(
            "identity_resolution gives this mapping no way to identify a record: no "
            'identifier claim has "role": "entity_unique" and no composite key is '
            'declared. Set "role": "entity_unique" on a claim whose value names exactly '
            "one record, or remove composite_from_identity_columns: false so the "
            "identity_columns key stays."
        )
    activation_gate_config = _activation_gate_config(definition)
    metadata_json = {
        "source_defined": True,
        "source_definition_kind": "tabular_mapping",
        "source_definition_version": 1,
        "mapping_id": str(mapping_id) if mapping_id is not None else None,
        "datatable_id": str(datatable_id) if datatable_id is not None else None,
        "schema_fingerprint": schema_fingerprint,
        "source_declared_strategy": declared_strategy,
    }
    hard, weak, roles, composite = validate_resolution_contract(
        entity_type_name=entity_type,
        hard_identifier_namespaces=[],
        weak_identifier_namespaces=[],
        strategy=strategy,
        identifier_role_config=identifier_role_config,
        composite_key_config=composite_key_config,
        activation_gate_config=activation_gate_config,
    )
    return CompiledSourceIdentityContract(
        entity_type_name=entity_type,
        strategy=strategy,
        hard_identifier_namespaces=hard,
        weak_identifier_namespaces=weak,
        identifier_role_config=roles,
        composite_key_config=composite,
        activation_gate_config=activation_gate_config,
        metadata_json=metadata_json,
    )


def reject_unknown_identity_keys(definition: dict[str, Any]) -> None:
    """Refuse keys Lodge does not read, so a misspelt setting is never a silent no-op.

    Called when a mapping is written, not when a saved one compiles: a stored
    config must keep materializing whatever it carries.
    """

    unknown = sorted(set(definition) - SOURCE_IDENTITY_DEFINITION_KEYS)
    if unknown:
        raise InvalidResolutionContractError(
            f"identity_resolution has unknown key(s) {unknown!r}. Allowed keys: "
            f"{sorted(SOURCE_IDENTITY_DEFINITION_KEYS - {'repair_history'})!r}."
        )
    claims = definition.get("identifier_claims")
    if not isinstance(claims, list):
        return
    for index, item in enumerate(claims):
        if not isinstance(item, dict):
            continue
        unknown = sorted(set(item) - IDENTIFIER_CLAIM_KEYS)
        if not unknown:
            continue
        roles = [key for key in unknown if key in IDENTIFIER_ROLES]
        hint = f' To set the claim\'s role, write "role": {roles[0]!r}.' if roles else ""
        raise InvalidResolutionContractError(
            f"identity_resolution.identifier_claims[{index}] has unknown key(s) "
            f"{unknown!r}. Allowed keys: {sorted(IDENTIFIER_CLAIM_KEYS)!r}.{hint}"
        )


def _claims_leave_no_identity(definition: dict[str, Any], claim_roles: set[str]) -> bool:
    """True when declared claims would otherwise switch off the identity-column key.

    Only the case that has no identity at all: weak-signal claims already
    compile to a QA-sample contract, and an explicit strategy, composite key
    or ``composite_from_identity_columns`` is the caller's choice.
    """

    return (
        bool(claim_roles)
        and "composite_keys" not in definition
        and definition.get("composite_from_identity_columns") is None
        and definition.get("strategy") in (None, RESOLUTION_STRATEGY_DETERMINISTIC_ONLY)
        and not claim_roles & {IDENTIFIER_ROLE_ENTITY_UNIQUE, IDENTIFIER_ROLE_WEAK_SIGNAL}
    )


def _default_source_strategy(
    *,
    identifier_role_config: dict[str, Any],
    composite_key_config: dict[str, Any],
) -> str:
    roles = {
        str(item.get("role") or "")
        for item in identifier_role_config.get("namespaces", [])
        if isinstance(item, dict)
    }
    has_entity_unique = IDENTIFIER_ROLE_ENTITY_UNIQUE in roles
    has_weak_signal = IDENTIFIER_ROLE_WEAK_SIGNAL in roles
    has_composite_key = bool(composite_key_config.get("keys"))
    if has_weak_signal and not has_entity_unique and not has_composite_key:
        return RESOLUTION_STRATEGY_QA_SAMPLE
    return RESOLUTION_STRATEGY_DETERMINISTIC_ONLY


def _identifier_claims(
    definition: dict[str, Any],
    *,
    allowed_columns: set[str],
) -> list[dict[str, Any]]:
    raw_claims = definition.get("identifier_claims") or []
    if not isinstance(raw_claims, list):
        raise InvalidResolutionContractError("identity_resolution.identifier_claims must be a list")
    claims: list[dict[str, Any]] = []
    for index, item in enumerate(raw_claims):
        if not isinstance(item, dict):
            raise InvalidResolutionContractError(
                f"identity_resolution.identifier_claims[{index}] must be an object"
            )
        namespace = normalize_namespace_name(str(item.get("namespace") or ""))
        column = str(item.get("column") or item.get("source_column") or "").strip()
        if column and column not in allowed_columns:
            raise InvalidResolutionContractError(
                f"identity_resolution.identifier_claims[{index}].column {column!r} "
                "is not mapped by this source definition"
            )
        role = _normalize_key(str(item.get("role") or IDENTIFIER_ROLE_COMPOSITE_COMPONENT))
        if role not in IDENTIFIER_ROLES:
            raise InvalidResolutionContractError(f"unknown identifier role: {role!r}")
        claims.append(
            {
                "namespace": namespace,
                "column": column,
                "role": role,
                "conflict_scope": item.get("conflict_scope"),
                "use_as_composite_component": item.get("use_as_composite_component"),
            }
        )
    return claims


def _identifier_claims_from_identity_columns(identity_columns: list[str]) -> list[dict[str, Any]]:
    claims: list[dict[str, Any]] = []
    registered_namespaces = {entry["name"] for entry in DEFAULT_IDENTITY_NAMESPACES}
    for column in identity_columns:
        try:
            namespace = normalize_namespace_name(column)
        except InvalidIdentityNamespaceError:
            continue
        if namespace not in registered_namespaces:
            continue
        claims.append(
            {
                "namespace": namespace,
                "column": column,
                "role": IDENTIFIER_ROLE_ENTITY_UNIQUE,
            }
        )
    return claims


def _identifier_role_config(claims: list[dict[str, Any]]) -> dict[str, Any]:
    by_namespace: dict[str, dict[str, str]] = {}
    for claim in claims:
        namespace = str(claim["namespace"])
        role = str(claim["role"])
        conflict_scope = claim.get("conflict_scope")
        previous = by_namespace.get(namespace)
        previous_conflict_scope = previous.get("conflict_scope") if previous else None
        if previous is not None and previous["role"] != role:
            raise InvalidResolutionContractError(
                f"identity namespace {namespace!r} has conflicting source-defined roles"
            )
        if (
            previous is not None
            and previous_conflict_scope is not None
            and conflict_scope is not None
            and previous_conflict_scope != conflict_scope
        ):
            raise InvalidResolutionContractError(
                f"identity namespace {namespace!r} has conflicting conflict scopes"
            )
        entry = {"namespace": namespace, "role": role}
        effective_conflict_scope = conflict_scope or previous_conflict_scope
        if effective_conflict_scope is not None:
            entry["conflict_scope"] = str(effective_conflict_scope)
        by_namespace[namespace] = entry
    return normalize_identifier_role_config(
        {"namespaces": [by_namespace[namespace] for namespace in sorted(by_namespace)]}
    )


def _composite_key_config(
    *,
    definition: dict[str, Any],
    identity_columns: list[str],
    property_column_to_property: dict[str, str],
    column_to_namespace: dict[str, str],
    row_fact_default: bool,
    allow_blank_identity_values: bool,
    mapping_id: uuid.UUID | None,
    datatable_id: uuid.UUID | None,
    schema_fingerprint: str | None,
) -> dict[str, Any]:
    raw_keys = definition.get("composite_keys")
    if raw_keys is None and (
        row_fact_default or definition.get("composite_from_identity_columns") is True
    ):
        raw_keys = [
            {
                "name": _default_composite_key_name(mapping_id),
                "columns": identity_columns,
                "scope": definition.get("default_scope") or "source_asset",
            }
        ]
    if raw_keys is None:
        return {}
    if not isinstance(raw_keys, list):
        raise InvalidResolutionContractError("identity_resolution.composite_keys must be a list")
    keys: list[dict[str, Any]] = []
    for index, item in enumerate(raw_keys):
        if not isinstance(item, dict):
            raise InvalidResolutionContractError(
                f"identity_resolution.composite_keys[{index}] must be an object"
            )
        name = str(item.get("name") or _default_composite_key_name(mapping_id)).strip()
        components = _raw_composite_components(
            item=item,
            identity_columns=identity_columns,
            property_column_to_property=property_column_to_property,
            column_to_namespace=column_to_namespace,
            allow_blank_identity_values=allow_blank_identity_values,
        )
        key_scope = _normalize_key(str(item.get("scope") or COMPOSITE_KEY_SCOPE_SOURCE_ASSET))
        scoped_components = _scope_components(components, scope=key_scope)
        raw_source = item.get("source")
        source_metadata = dict(raw_source) if isinstance(raw_source, dict) else {}
        keys.append(
            {
                "name": name,
                "role": str(item.get("role") or "entity_unique"),
                "scope": key_scope,
                "components": scoped_components,
                "source": {
                    "kind": "tabular_mapping",
                    "mapping_id": str(mapping_id) if mapping_id is not None else None,
                    "datatable_id": str(datatable_id) if datatable_id is not None else None,
                    "schema_fingerprint": schema_fingerprint,
                    **source_metadata,
                },
            }
        )
    return normalize_composite_key_config({"keys": keys})


def _raw_composite_components(
    *,
    item: dict[str, Any],
    identity_columns: list[str],
    property_column_to_property: dict[str, str],
    column_to_namespace: dict[str, str],
    allow_blank_identity_values: bool,
) -> list[dict[str, Any]]:
    if isinstance(item.get("components"), list):
        return list(item["components"])
    raw_columns = item.get("columns") or identity_columns
    columns = _string_list(raw_columns, "identity_resolution.composite_keys.columns")
    components: list[dict[str, Any]] = []
    for column in columns:
        if allow_blank_identity_values and column in identity_columns:
            components.append(
                {
                    "kind": "property",
                    "path": ["_tabular", "identity", column],
                    "allow_blank": True,
                }
            )
            continue
        namespace = column_to_namespace.get(column)
        if namespace is not None:
            components.append({"kind": "identifier", "namespace": namespace})
            continue
        if column in identity_columns:
            components.append({"kind": "property", "path": ["_tabular", "identity", column]})
            continue
        property_name = property_column_to_property.get(column)
        if property_name is None:
            raise InvalidResolutionContractError(
                f"identity_resolution composite column {column!r} is not mapped"
            )
        components.append({"kind": "property", "path": property_name})
    return components


def _scope_components(components: list[dict[str, Any]], *, scope: str) -> list[dict[str, Any]]:
    normalized_scope = _normalize_key(scope)
    if normalized_scope == "project":
        return components
    if normalized_scope != "source_asset":
        raise InvalidResolutionContractError(
            "identity_resolution composite key scope must be 'source_asset' or 'project'"
        )
    if any(component.get("kind") == "source_asset_id" for component in components):
        return components
    return [{"kind": "source_asset_id"}, *components]


def _definition_is_project_scoped(definition: dict[str, Any]) -> bool:
    if _normalize_key(str(definition.get("default_scope") or "")) == COMPOSITE_KEY_SCOPE_PROJECT:
        return True
    for key in definition.get("composite_keys") or []:
        if (
            isinstance(key, dict)
            and _normalize_key(str(key.get("scope") or "")) == COMPOSITE_KEY_SCOPE_PROJECT
        ):
            return True
    return False


def _activation_gate_config(definition: dict[str, Any]) -> dict[str, Any]:
    raw = definition.get("activation_gates") or {}
    if not isinstance(raw, dict):
        raise InvalidResolutionContractError(
            "identity_resolution.activation_gates must be an object"
        )
    gates = {
        "enabled": True,
        "source_definition_required": True,
        "fail_on_candidate_truncation": True,
        "max_hard_identifier_conflicts": 0,
        "max_divergent_duplicate_block_size": DEFAULT_SOURCE_MAX_DUPLICATE_BLOCK_SIZE,
    }
    # A project-scoped key merges the same entity across sources on purpose, and
    # each source contributes different columns, so every merge block is
    # "divergent" (differing payloads) by construction. Capping divergent-block
    # count would block exactly that expected case, so only source-scoped keys
    # get the strict cap. The block-*size* cap still applies as a backstop, and
    # explicit activation_gates in the mapping config always win.
    if not _definition_is_project_scoped(definition):
        gates["max_divergent_composite_key_blocks"] = 0
    gates.update(raw)
    return gates


def property_column_lookup(mapping_config: dict[str, Any]) -> dict[str, str]:
    """Each mapped source column and the property it maps to."""
    lookup: dict[str, str] = {}
    for item in mapping_config.get("property_mappings") or []:
        if not isinstance(item, dict):
            continue
        column = str(item.get("column") or "").strip()
        prop = str(item.get("property") or "").strip()
        if column and prop:
            lookup[column] = prop
    return lookup


def _string_list(raw: Any, label: str) -> list[str]:
    if not isinstance(raw, list) or not all(isinstance(item, str) for item in raw):
        raise InvalidResolutionContractError(f"{label} must be a list of strings")
    values = [item.strip() for item in raw if item.strip()]
    if not values:
        raise InvalidResolutionContractError(f"{label} cannot be empty")
    return values


def _default_composite_key_name(mapping_id: uuid.UUID | None) -> str:
    if mapping_id is None:
        return "source_identity"
    return f"source_identity_{mapping_id.hex[:12]}"


def is_row_or_fact_entity_type(entity_type: str) -> bool:
    return (
        entity_type.startswith("derived_")
        or entity_type in DEFAULT_SHARED_IDENTIFIER_UNSAFE_ENTITY_TYPES
    )
