"""Connector-node runtime input override contract."""

from __future__ import annotations

from typing import Any

import backend.modules.managed_pipelines.runs.assets as _run_assets
from backend.models.pipelines import ManagedPipelineRunNode
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.service import (
    CONNECTOR_NODE_CONFIG_KEY,
    ManagedPipelineValidationError,
)


def connector_runtime_config_overrides(
    definition_node: ExecutionNode,
    run_nodes: dict[str, ManagedPipelineRunNode],
) -> dict[str, Any]:
    config = definition_node.config or {}
    raw_node_config = config.get(CONNECTOR_NODE_CONFIG_KEY)
    if raw_node_config is None:
        overrides: dict[str, Any] = {}
    elif isinstance(raw_node_config, dict):
        overrides = dict(raw_node_config)
    else:
        raise ManagedPipelineValidationError(f"{CONNECTOR_NODE_CONFIG_KEY} must be an object")

    bindings = config.get("input_bindings")
    if bindings is None:
        return overrides
    if not isinstance(bindings, list):
        raise ManagedPipelineValidationError("input_bindings must be a list")

    seen_config_fields: set[str] = set()
    for binding in bindings:
        if not isinstance(binding, dict):
            raise ManagedPipelineValidationError("input_bindings entries must be objects")
        upstream_key = binding.get("upstream_node_key")
        if not isinstance(upstream_key, str) or not upstream_key.strip():
            continue
        config_field = binding.get("config_field")
        if not isinstance(config_field, str) or not config_field.strip():
            raise ManagedPipelineValidationError(
                "input_bindings entries with upstream_node_key require config_field"
            )
        normalized_config_field = config_field.strip()
        if normalized_config_field in seen_config_fields:
            raise ManagedPipelineValidationError(
                f"connector input_bindings duplicate config_field {normalized_config_field!r}"
            )
        seen_config_fields.add(normalized_config_field)
        asset_kind = str(binding.get("asset_kind") or AssetKind.DATATABLE.value)
        role = binding.get("role")
        asset = _run_assets.first_output_asset(
            run_nodes,
            upstream_key.strip(),
            asset_kind=asset_kind,
            role=str(role) if isinstance(role, str) and role.strip() else None,
        )
        if asset is None:
            raise ManagedPipelineValidationError(
                f"upstream node {upstream_key!r} did not produce a usable {asset_kind} asset"
            )
        overrides[normalized_config_field] = str(asset["asset_id"])
        if normalized_config_field == "seed_datatable_id":
            overrides.setdefault("seed_mode", "datatable")
    return overrides
