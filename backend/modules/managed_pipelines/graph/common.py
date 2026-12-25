"""Shared helpers for managed pipeline graph views."""

from __future__ import annotations

import uuid
from typing import Any, Optional

from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineNode,
    ManagedPipelineNodeType,
)
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.service import (
    ManagedPipelineNotFoundError,
)
from backend.modules.managed_pipelines.typed_io import (
    INPUT_BINDINGS_KEY,
    UPSTREAM_KEY,
    UPSTREAM_KEYS,
    DeclaredAsset,
)

_ASSET_KIND_VALUES = {kind.value for kind in AssetKind}


def _coerce_uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def _node_asset_refs(node: ManagedPipelineNode) -> list[dict[str, Any]]:
    config = node.config or {}
    refs: list[dict[str, Any]] = []

    def add(kind: str, field: str, role: str) -> None:
        raw = config.get(field)
        asset_id = _coerce_uuid(raw)
        if asset_id is None:
            return
        refs.append({"asset_kind": kind, "asset_id": str(asset_id), "role": role})

    if node.node_type == ManagedPipelineNodeType.CONNECTOR_SYNC.value:
        add("connector_config", "connector_id", "source_connector")
    elif node.node_type == ManagedPipelineNodeType.CONNECTOR_WRITE.value:
        add("connector_config", "connector_id", "destination_connector")
    elif node.node_type == ManagedPipelineNodeType.TRANSFORM_RUN.value:
        add(AssetKind.TRANSFORM.value, "transform_id", "transform_definition")
    elif node.node_type == ManagedPipelineNodeType.FUNCTION_RUN.value:
        add("function", "function_id", "function_definition")
    elif node.node_type == ManagedPipelineNodeType.AGENT_RUN.value:
        add("workflow_agent_task", "agent_task_id", "agent_task_definition")
    elif node.node_type == ManagedPipelineNodeType.DATATABLE_MATERIALIZATION.value:
        add(AssetKind.DATATABLE.value, "datatable_id", "datatable")
    elif node.node_type == ManagedPipelineNodeType.QUALITY_CHECK.value:
        add("data_quality_rule", "rule_id", "quality_rule")
    elif node.node_type == ManagedPipelineNodeType.NOTIFICATION.value:
        add("alert_channel", "channel_id", "notification_channel")
    elif node.node_type == ManagedPipelineNodeType.EXTERNAL_WEBHOOK.value:
        add("webhook_subscription", "webhook_subscription_id", "webhook")
    return refs


def _definition_scope(definition: ManagedPipelineDefinition, project: Project) -> None:
    if definition.project_id != project.id or definition.tenant_id != project.tenant_id:
        raise ManagedPipelineNotFoundError("pipeline definition not found")


def _pipeline_edges(nodes: list[ManagedPipelineNode]) -> list[dict[str, Any]]:
    node_keys = {node.node_key for node in nodes}
    edges: list[dict[str, Any]] = []
    for node in nodes:
        for dep in node.dependencies or []:
            source = str(dep.get("node_key") or "")
            edges.append(
                {
                    "source_node_key": source,
                    "target_node_key": node.node_key,
                    "edge_type": "pipeline_dependency",
                    "required": bool(dep.get("required", True)),
                    "on_failure": str(dep.get("on_failure") or "stop_downstream"),
                    "include_upstream": bool(dep.get("include_upstream", False)),
                    "resolved": source in node_keys,
                }
            )
    return edges


def _declared_payload(asset: Optional[DeclaredAsset]) -> Optional[dict[str, Any]]:
    return asset.to_dict() if asset is not None else None


def _coerce_upstream_key(config: Optional[dict[str, Any]]) -> Optional[str]:
    raw = (config or {}).get(UPSTREAM_KEY)
    if not isinstance(raw, str):
        return None
    trimmed = raw.strip()
    return trimmed or None


def _coerce_upstream_keys(config: Optional[dict[str, Any]]) -> list[str]:
    config = config or {}
    keys: list[str] = []
    single = _coerce_upstream_key(config)
    if single:
        keys.append(single)
    raw_many = config.get(UPSTREAM_KEYS)
    if isinstance(raw_many, list):
        keys.extend(item.strip() for item in raw_many if isinstance(item, str) and item.strip())
    raw_bindings = config.get(INPUT_BINDINGS_KEY)
    if isinstance(raw_bindings, list):
        for binding in raw_bindings:
            if not isinstance(binding, dict):
                continue
            raw_key = binding.get("upstream_node_key")
            if isinstance(raw_key, str) and raw_key.strip():
                keys.append(raw_key.strip())
    return sorted(set(keys))


__all__ = [
    "_ASSET_KIND_VALUES",
    "_coerce_uuid",
    "_coerce_upstream_key",
    "_coerce_upstream_keys",
    "_declared_payload",
    "_definition_scope",
    "_node_asset_refs",
    "_pipeline_edges",
]
