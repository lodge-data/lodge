"""Combine and compare the identity rules several source mappings state for one type."""

from __future__ import annotations

from typing import Any

from backend.modules.ontology.identity_resolution.types import (
    InvalidResolutionContractError,
    normalize_composite_key_config,
    normalize_identifier_role_config,
)


def merge_identifier_roles(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    merged: dict[str, dict[str, Any]] = {}
    for config in (normalize_identifier_role_config(left), normalize_identifier_role_config(right)):
        for item in config.get("namespaces", []):
            namespace = str(item["namespace"])
            role = str(item["role"])
            previous = merged.get(namespace)
            if previous is not None and previous["role"] != role:
                raise InvalidResolutionContractError(
                    f"identity namespace {namespace!r} has conflicting source-defined roles"
                )
            if (
                previous is not None
                and previous.get("conflict_scope") is not None
                and item.get("conflict_scope") is not None
                and previous["conflict_scope"] != item["conflict_scope"]
            ):
                raise InvalidResolutionContractError(
                    f"identity namespace {namespace!r} has conflicting conflict scopes"
                )
            merged[namespace] = {
                "namespace": namespace,
                "role": role,
                **(
                    {
                        "conflict_scope": item.get("conflict_scope")
                        or (previous or {}).get("conflict_scope")
                    }
                    if item.get("conflict_scope") or (previous or {}).get("conflict_scope")
                    else {}
                ),
            }
    return normalize_identifier_role_config(
        {"namespaces": [merged[namespace] for namespace in sorted(merged)]}
    )


def merge_composite_keys(
    left: dict[str, Any],
    right: dict[str, Any],
) -> dict[str, Any]:
    merged: dict[str, dict[str, Any]] = {}
    left_config = normalize_composite_key_config(left)
    right_config = normalize_composite_key_config(right)
    for item in left_config.get("keys", []):
        _add_composite_key(merged, item)
    for item in right_config.get("keys", []):
        _add_composite_key(merged, item)
    return normalize_composite_key_config({"keys": list(merged.values())})


def _add_composite_key(
    merged: dict[str, dict[str, Any]],
    item: dict[str, Any],
) -> None:
    name = str(item["name"])
    previous = merged.get(name)
    if previous is not None and previous != item:
        raise InvalidResolutionContractError(
            f"composite key {name!r} has conflicting source definitions"
        )
    merged[name] = item


def merge_activation_gates(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    merged = {**left, **right}
    for key in (
        "max_auto_merge_candidates",
        "max_candidate_pairs_considered",
        "max_divergent_duplicate_block_size",
        "max_duplicate_block_size",
        "max_hard_identifier_conflicts",
        "max_cannot_link",
        "max_oversized_blocks",
    ):
        if key in left and key in right:
            merged[key] = min(int(left[key]), int(right[key]))
    for key in ("source_definition_required", "fail_on_candidate_truncation"):
        if key in left or key in right:
            merged[key] = bool(left.get(key)) or bool(right.get(key))
    if "enabled" in left or "enabled" in right:
        merged["enabled"] = bool(left.get("enabled", True)) and bool(right.get("enabled", True))
    return merged


def same_composite_keys(left: dict[str, Any] | None, right: dict[str, Any] | None) -> bool:
    """Whether two configs state the same keys, in any order or stored spelling.

    Keys are looked up by their unique name, so their order carries no meaning. A
    contract edit appends a key while a source sync lists declared keys first:
    comparing the lists made the next sync mint a version for the reorder alone,
    which failed the pipeline run it happened in.
    """

    return _keys_by_name(left) == _keys_by_name(right)


def _keys_by_name(config: dict[str, Any] | None) -> dict[str, dict[str, Any]]:
    keys = normalize_composite_key_config(config or {}).get("keys", [])
    return {str(key["name"]): key for key in keys}
