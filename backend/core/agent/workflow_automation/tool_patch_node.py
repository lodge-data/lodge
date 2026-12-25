"""patch_node config/dependency mutation helpers for WorkflowAutomationControlTool."""

from __future__ import annotations

from copy import deepcopy
from typing import Any

from backend.models.pipelines.schemas import (
    ManagedPipelineDependencySpec,
    ManagedPipelineNodeSpec,
)


def _node_spec_snapshot(node: ManagedPipelineNodeSpec) -> dict[str, Any]:
    return node.model_dump(mode="json")


def _apply_node_patch(
    node: ManagedPipelineNodeSpec,
    *,
    updates: dict[str, Any],
    removals: list[str],
) -> None:
    for raw_path, value in updates.items():
        path = str(raw_path or "").strip()
        if not path:
            raise ValueError("patch_node set paths must not be empty")
        if path in {"node_key", "node_type", "id", "definition_id", "project_id"}:
            raise ValueError(f"patch_node cannot change {path}")
        if path == "display_name":
            node.display_name = str(value) if value is not None else None
            continue
        if path == "enabled":
            if not isinstance(value, bool):
                raise ValueError("enabled must be a boolean")
            node.enabled = value
            continue
        if path == "position":
            if not isinstance(value, dict):
                raise ValueError("position must be an object")
            node.position = deepcopy(value)
            continue
        if path == "dependencies":
            node.dependencies = _coerce_patch_dependencies(value)
            continue
        if path == "config":
            if not isinstance(value, dict):
                raise ValueError("config must be an object")
            node.config = deepcopy(value)
            continue
        if path.startswith("config."):
            config = deepcopy(node.config or {})
            _set_nested_config_value(config, path.removeprefix("config."), value)
            node.config = config
            continue
        raise ValueError(
            "patch_node set paths must be display_name, enabled, position, "
            "dependencies, config, or config.*"
        )
    for raw_path in removals:
        path = raw_path.strip()
        if not path.startswith("config."):
            raise ValueError("patch_node unset paths must be config.*")
        config = deepcopy(node.config or {})
        _unset_nested_config_value(config, path.removeprefix("config."))
        node.config = config


def _coerce_patch_dependencies(value: Any) -> list[ManagedPipelineDependencySpec]:
    if not isinstance(value, list):
        raise ValueError("dependencies must be an array")
    dependencies: list[ManagedPipelineDependencySpec] = []
    for index, raw in enumerate(value):
        if isinstance(raw, str):
            dependencies.append(ManagedPipelineDependencySpec(node_key=raw))
            continue
        if isinstance(raw, dict):
            dependencies.append(ManagedPipelineDependencySpec(**raw))
            continue
        raise ValueError(f"dependencies[{index}] must be a node key or dependency object")
    return dependencies


def _set_nested_config_value(config: dict[str, Any], path: str, value: Any) -> None:
    parts = _config_path_parts(path)
    cursor = config
    for part in parts[:-1]:
        existing = cursor.get(part)
        if existing is None:
            existing = {}
            cursor[part] = existing
        if not isinstance(existing, dict):
            raise ValueError(f"config.{'.'.join(parts)} cannot descend into {part!r}")
        cursor = existing
    cursor[parts[-1]] = deepcopy(value)


def _unset_nested_config_value(config: dict[str, Any], path: str) -> None:
    parts = _config_path_parts(path)
    cursor = config
    for part in parts[:-1]:
        existing = cursor.get(part)
        if existing is None:
            return
        if not isinstance(existing, dict):
            return
        cursor = existing
    cursor.pop(parts[-1], None)


def _config_path_parts(path: str) -> list[str]:
    parts = [part.strip() for part in path.split(".")]
    if not parts or any(not part for part in parts):
        raise ValueError("config patch paths must contain non-empty dot segments")
    return parts


def _node_patch_changes(
    before: dict[str, Any],
    after: dict[str, Any],
) -> list[dict[str, Any]]:
    paths = [
        "display_name",
        "enabled",
        "position",
        "dependencies",
        "config",
    ]
    return [
        {"path": path, "before": before.get(path), "after": after.get(path)}
        for path in paths
        if before.get(path) != after.get(path)
    ]
