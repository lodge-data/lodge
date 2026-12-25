"""Operator policy that source-defined resolution contracts carry forward."""

from __future__ import annotations

from dataclasses import replace

from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.modules.ontology.identity_resolution.source_contracts.source_contracts import (
    CompiledSourceIdentityContract,
)
from backend.modules.ontology.identity_resolution.types import (
    _normalize_key,
    normalize_composite_key_config,
    normalize_identifier_role_config,
)


def preserve_non_tabular_namespace_policy(
    current: EntityResolutionContract,
    desired: CompiledSourceIdentityContract,
) -> CompiledSourceIdentityContract:
    """Keep stronger project/manual contracts from being weakened by one source."""

    if _is_unpreserved_tabular_source_contract(current):
        return desired
    hard = _merge_namespace_lists(
        list(current.hard_identifier_namespaces or []),
        desired.hard_identifier_namespaces,
    )
    hard_set = set(hard)
    weak = [
        namespace
        for namespace in _merge_namespace_lists(
            list(current.weak_identifier_namespaces or []),
            desired.weak_identifier_namespaces,
        )
        if namespace not in hard_set
    ]
    if hard == desired.hard_identifier_namespaces and weak == desired.weak_identifier_namespaces:
        return desired
    return replace(
        desired,
        hard_identifier_namespaces=hard,
        weak_identifier_namespaces=weak,
        metadata_json={
            **desired.metadata_json,
            "preserved_namespace_policy_from_contract_id": str(current.id),
        },
    )


def _is_unpreserved_tabular_source_contract(contract: EntityResolutionContract) -> bool:
    metadata = dict(contract.metadata_json or {})
    return metadata.get("source_definition_kind") == "tabular_mapping" and not metadata.get(
        "preserved_namespace_policy_from_contract_id"
    )


def _merge_namespace_lists(left: list[str], right: list[str]) -> list[str]:
    merged: list[str] = []
    seen: set[str] = set()
    for namespace in [*left, *right]:
        normalized = _normalize_key(namespace)
        if not normalized or normalized in seen:
            continue
        merged.append(normalized)
        seen.add(normalized)
    return merged


def preserve_declared_composite_keys(
    current: EntityResolutionContract,
    desired: CompiledSourceIdentityContract,
) -> CompiledSourceIdentityContract:
    """Carry composite keys an operator or agent declared past a source resync.

    A tabular mapping owns only the keys compiled from it (``source.kind`` is
    ``tabular_mapping``); every materialization recompiles those. A key declared
    on the contract itself, typically a project-scoped key that links the same
    entity across several source tables, is not the mapping's to drop. Rebuilding
    the config from mappings alone erased it on the next materialization with no
    trace. A declared key whose name a compiled key now uses is the one
    exception: the compiled key keeps the name, and the dropped key is recorded
    in metadata_json so the loss is visible on the contract.
    """

    declared = [
        key
        for key in normalize_composite_key_config(current.composite_key_config or {}).get(
            "keys", []
        )
        if (key.get("source") or {}).get("kind") != "tabular_mapping"
    ]
    if not declared:
        return desired
    compiled = list(desired.composite_key_config.get("keys", []))
    compiled_names = {str(key["name"]) for key in compiled}
    kept = [key for key in declared if str(key["name"]) not in compiled_names]
    shadowed = sorted(str(key["name"]) for key in declared if str(key["name"]) in compiled_names)
    metadata = dict(desired.metadata_json)
    if shadowed:
        metadata["shadowed_declared_composite_keys"] = shadowed
    return replace(
        desired,
        composite_key_config=normalize_composite_key_config({"keys": [*kept, *compiled]}),
        metadata_json=metadata,
    )


def preserve_declared_identifier_roles(
    current: EntityResolutionContract,
    desired: CompiledSourceIdentityContract,
) -> CompiledSourceIdentityContract:
    """Carry identifier roles declared on the contract itself past a source resync.

    A tabular mapping owns only the roles its own ``identifier_claims`` compile
    to; the contract records each mapping's share in its
    ``source_definition_fragments``. A role on the contract that no fragment
    contributed was declared by an operator or agent -- typically ``email`` as
    ``entity_unique`` so another mapping can link to these records by it -- and
    is not the mapping's to drop. Rebuilding the roles from mappings alone
    erased it on the next materialization, and every mapping that linked by
    that namespace then failed validation. A declared role whose namespace a
    mapping now claims differently (another role or conflict scope) is the one
    exception: the mapping's entry wins, and the dropped role is recorded in
    metadata_json so the loss is visible on the contract.
    """

    current_roles = normalize_identifier_role_config(current.identifier_role_config or {})
    if not current_roles:
        return desired
    contributed = _fragment_role_namespaces(current)
    compiled = normalize_identifier_role_config(desired.identifier_role_config).get(
        "namespaces", []
    )
    compiled_by_namespace = {item["namespace"]: item for item in compiled}
    kept: list[dict] = []
    shadowed: list[str] = []
    for item in current_roles["namespaces"]:
        namespace = item["namespace"]
        if namespace in contributed:
            continue
        if namespace not in compiled_by_namespace:
            kept.append(item)
        elif compiled_by_namespace[namespace] != item:
            shadowed.append(namespace)
    if not kept and not shadowed:
        return desired
    metadata = dict(desired.metadata_json)
    if shadowed:
        metadata["shadowed_declared_identifier_roles"] = sorted(shadowed)
    return replace(
        desired,
        identifier_role_config=normalize_identifier_role_config(
            {"namespaces": sorted([*kept, *compiled], key=lambda item: item["namespace"])}
        ),
        metadata_json=metadata,
    )


def _fragment_role_namespaces(contract: EntityResolutionContract) -> set[str]:
    """Namespaces whose role some mapping fragment of ``contract`` contributed."""

    namespaces: set[str] = set()
    for fragment in (contract.metadata_json or {}).get("source_definition_fragments") or []:
        roles = normalize_identifier_role_config(fragment.get("identifier_role_config") or {})
        namespaces.update(item["namespace"] for item in roles.get("namespaces", []))
    return namespaces
