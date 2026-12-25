"""Config binding helpers for managed-pipeline typed IO."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.typed_io.common import (
    INPUT_BINDINGS_KEY,
    PRIMITIVE_ASSET_BUNDLE,
    UPSTREAM_KEY,
    UPSTREAM_KEYS,
    DeclaredAsset,
    UpstreamLinkError,
    coerce_uuid,
)


def connector_input_bindings(config: Mapping[str, Any]) -> list[DeclaredAsset]:
    declared: list[DeclaredAsset] = []
    for binding in input_bindings(config, node_key=None):
        raw_kind = binding.get("asset_kind") or AssetKind.DATATABLE.value
        asset_kind = str(raw_kind)
        raw_id = binding.get("asset_id")
        asset_id = coerce_uuid(raw_id)
        role = binding.get("role") or binding.get("name") or binding.get("config_field")
        declared.append(
            DeclaredAsset(
                asset_kind=asset_kind,
                asset_id=asset_id,
                display_name=str(binding.get("display_name") or role or asset_kind),
                role=str(role) if role is not None else None,
            )
        )
    return declared


def transform_dynamic_input_bindings(
    config: Mapping[str, Any],
    transform_inputs: Sequence[Mapping[str, Any]],
) -> list[DeclaredAsset]:
    bindings = input_bindings(config, node_key=None)
    if bindings:
        declared: list[DeclaredAsset] = []
        for index, binding in enumerate(bindings):
            upstream_key = binding.get("upstream_node_key")
            if not isinstance(upstream_key, str) or not upstream_key.strip():
                continue
            input_entry = input_entry_for_binding(
                transform_inputs,
                input_name=binding.get("input_name"),
                fallback_index=index,
            )
            raw_kind = binding.get("asset_kind")
            asset_kind = (
                str(raw_kind)
                if isinstance(raw_kind, str) and raw_kind != PRIMITIVE_ASSET_BUNDLE
                else str(
                    input_entry.get("kind") if input_entry is not None else PRIMITIVE_ASSET_BUNDLE
                )
            )
            role = binding.get("input_name") or binding.get("role") or upstream_key
            declared.append(
                DeclaredAsset(
                    asset_kind=asset_kind,
                    asset_id=None,
                    display_name=str(binding.get("display_name") or role or f"input {index + 1}"),
                    role=str(role) if role is not None else None,
                )
            )
        return declared

    upstream_keys = configured_upstream_node_keys(config, node_key=None)
    if not upstream_keys:
        return []

    input_entries = [
        entry
        for entry in transform_inputs
        if isinstance(entry, Mapping)
        and entry.get("kind") in {AssetKind.DATATABLE.value, AssetKind.DOCUMENT.value}
    ]
    declared = []
    for index, upstream_key in enumerate(upstream_keys):
        input_entry = input_entries[index] if index < len(input_entries) else None
        role = (
            str(input_entry.get("name"))
            if input_entry is not None and input_entry.get("name")
            else upstream_key
        )
        asset_kind = (
            str(input_entry.get("kind"))
            if input_entry is not None and input_entry.get("kind")
            else PRIMITIVE_ASSET_BUNDLE
        )
        declared.append(
            DeclaredAsset(
                asset_kind=asset_kind,
                asset_id=None,
                display_name=role,
                role=role,
            )
        )
    return declared


def input_entry_for_binding(
    transform_inputs: Sequence[Mapping[str, Any]],
    *,
    input_name: Any,
    fallback_index: int,
) -> Mapping[str, Any] | None:
    eligible = [
        entry
        for entry in transform_inputs
        if isinstance(entry, Mapping)
        and entry.get("kind") in {AssetKind.DATATABLE.value, AssetKind.DOCUMENT.value}
    ]
    if isinstance(input_name, str) and input_name.strip():
        for entry in eligible:
            if entry.get("name") == input_name.strip():
                return entry
    return eligible[fallback_index] if fallback_index < len(eligible) else None


def configured_upstream_node_keys(config: Mapping[str, Any], *, node_key: str | None) -> list[str]:
    keys: list[str] = []
    raw = config.get(UPSTREAM_KEY)
    if raw is not None:
        if not isinstance(raw, str) or not raw.strip():
            label = f"node {node_key!r} " if node_key else ""
            raise UpstreamLinkError(f"{label}upstream_node_key must be a non-empty string")
        keys.append(raw.strip())
    for upstream_key in upstream_node_keys(config, node_key=node_key):
        if upstream_key not in keys:
            keys.append(upstream_key)
    return keys


def upstream_node_keys(config: Mapping[str, Any], *, node_key: str | None) -> list[str]:
    raw = config.get(UPSTREAM_KEYS)
    if raw is None:
        return []
    if not isinstance(raw, list):
        label = f"node {node_key!r} " if node_key else ""
        raise UpstreamLinkError(f"{label}upstream_node_keys must be a list")
    keys: list[str] = []
    for item in raw:
        if not isinstance(item, str) or not item.strip():
            label = f"node {node_key!r} " if node_key else ""
            raise UpstreamLinkError(f"{label}upstream_node_keys entries must be non-empty strings")
        keys.append(item.strip())
    return keys


def input_bindings(
    config: Mapping[str, Any],
    *,
    node_key: str | None,
) -> list[Mapping[str, Any]]:
    raw = config.get(INPUT_BINDINGS_KEY)
    if raw is None:
        return []
    if not isinstance(raw, list):
        label = f"node {node_key!r} " if node_key else ""
        raise UpstreamLinkError(f"{label}input_bindings must be a list")
    bindings: list[Mapping[str, Any]] = []
    for item in raw:
        if not isinstance(item, Mapping):
            label = f"node {node_key!r} " if node_key else ""
            raise UpstreamLinkError(f"{label}input_bindings entries must be objects")
        bindings.append(item)
    return bindings
