"""Resolve explicit external-trigger payload bindings in node configuration."""

from __future__ import annotations

from dataclasses import replace
from typing import TYPE_CHECKING, Any

from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.external_triggers import TRIGGER_PAYLOAD_FINGERPRINT_KEY

if TYPE_CHECKING:
    import uuid

    from sqlmodel import Session

    from backend.modules.managed_pipelines.graph.execution import ExecutionNode

TRIGGER_BINDING_KEY = "$trigger"
UPSTREAM_BINDING_KEY = "$upstream"


def trigger_binding_paths(value: Any) -> set[str]:
    paths: set[str] = set()
    if isinstance(value, dict):
        if set(value) == {TRIGGER_BINDING_KEY}:
            path = str(value[TRIGGER_BINDING_KEY] or "").strip()
            if not path:
                raise ManagedPipelineValidationError("$trigger binding path must not be empty")
            paths.add(path)
        else:
            for child in value.values():
                paths.update(trigger_binding_paths(child))
    elif isinstance(value, list):
        for child in value:
            paths.update(trigger_binding_paths(child))
    return paths


def upstream_binding_node_keys(value: Any) -> set[str]:
    keys: set[str] = set()
    if isinstance(value, dict):
        if set(value) == {UPSTREAM_BINDING_KEY}:
            binding = value[UPSTREAM_BINDING_KEY]
            if not isinstance(binding, dict):
                raise ManagedPipelineValidationError("$upstream binding must be an object")
            node_key = str(binding.get("node_key") or "").strip()
            field = str(binding.get("field") or "").strip()
            if not node_key or not field:
                raise ManagedPipelineValidationError(
                    "$upstream binding requires node_key and field"
                )
            keys.add(node_key)
        else:
            for child in value.values():
                keys.update(upstream_binding_node_keys(child))
    elif isinstance(value, list):
        for child in value:
            keys.update(upstream_binding_node_keys(child))
    return keys


def resolve_trigger_bindings(
    node: ExecutionNode,
    run_input_fingerprints: dict[str, Any],
) -> ExecutionNode:
    paths = trigger_binding_paths(node.config)
    if not paths:
        return node
    payload = run_input_fingerprints.get(TRIGGER_PAYLOAD_FINGERPRINT_KEY)
    if not isinstance(payload, dict):
        raise ManagedPipelineValidationError(
            f"node {node.node_key!r} requires an external trigger payload"
        )
    return replace(node, config=resolve_trigger_value(node.config, payload))


def resolve_upstream_bindings(
    node: ExecutionNode,
    run_nodes: dict[str, Any],
    *,
    session: "Session",
    project_id: "uuid.UUID",
    tenant_id: "uuid.UUID | None",
) -> ExecutionNode:
    """Resolve $upstream selectors against completed run nodes.

    Session/project scope is required because upstream rows may live in a
    materialized DataTable (every function output in a live
    run) that must be hydrated to read the bound field.
    """

    hydration_cache: dict[str, list[dict[str, Any]]] = {}
    return replace(
        node,
        config=_resolve_upstream_value(
            node.config,
            run_nodes,
            session=session,
            project_id=project_id,
            tenant_id=tenant_id,
            hydration_cache=hydration_cache,
        ),
    )


def resolve_validation_bindings(value: Any) -> Any:
    """Replace upstream selectors with shape-compatible values for config validation."""
    if isinstance(value, dict):
        if set(value) == {UPSTREAM_BINDING_KEY}:
            binding = value[UPSTREAM_BINDING_KEY]
            field = str(binding.get("field") or "") if isinstance(binding, dict) else ""
            return "00000000-0000-4000-8000-000000000001" if field.endswith("_id") else "sample"
        return {key: resolve_validation_bindings(child) for key, child in value.items()}
    if isinstance(value, list):
        return [resolve_validation_bindings(child) for child in value]
    return value


def _resolve_upstream_value(
    value: Any,
    run_nodes: dict[str, Any],
    *,
    session: "Session",
    project_id: "uuid.UUID",
    tenant_id: "uuid.UUID | None",
    hydration_cache: dict[str, list[dict[str, Any]]],
) -> Any:
    if isinstance(value, dict):
        if set(value) == {UPSTREAM_BINDING_KEY}:
            binding = value[UPSTREAM_BINDING_KEY]
            if not isinstance(binding, dict):
                raise ManagedPipelineValidationError("$upstream binding must be an object")
            node_key = str(binding.get("node_key") or "").strip()
            field = str(binding.get("field") or "").strip()
            if not node_key or not field:
                raise ManagedPipelineValidationError(
                    "$upstream binding requires node_key and field"
                )
            from backend.modules.managed_pipelines.upstream_rows import (
                run_node_output_rows,
            )

            rows = run_node_output_rows(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                upstream_node_key=node_key,
                run_node=run_nodes.get(node_key),
                hydration_cache=hydration_cache,
            )
            values = [row[field] for row in rows if field in row and row[field] is not None]
            if len(values) != 1:
                raise ManagedPipelineValidationError(
                    f"$upstream binding {node_key}.{field} requires exactly one value; "
                    f"found {len(values)}"
                )
            return values[0]
        return {
            key: _resolve_upstream_value(
                child,
                run_nodes,
                session=session,
                project_id=project_id,
                tenant_id=tenant_id,
                hydration_cache=hydration_cache,
            )
            for key, child in value.items()
        }
    if isinstance(value, list):
        return [
            _resolve_upstream_value(
                child,
                run_nodes,
                session=session,
                project_id=project_id,
                tenant_id=tenant_id,
                hydration_cache=hydration_cache,
            )
            for child in value
        ]
    return value


def schema_declares_path(schema: dict[str, Any], path: str) -> bool:
    current: Any = schema
    for part in path.split("."):
        if not isinstance(current, dict) or current.get("type") != "object":
            return False
        properties = current.get("properties")
        if not isinstance(properties, dict) or part not in properties:
            return False
        current = properties[part]
    return True


def resolve_trigger_value(value: Any, payload: dict[str, Any]) -> Any:
    if isinstance(value, dict):
        if set(value) == {TRIGGER_BINDING_KEY}:
            return _payload_value(payload, str(value[TRIGGER_BINDING_KEY]))
        return {
            key: resolve_trigger_value(child, payload) for key, child in value.items()
        }
    if isinstance(value, list):
        return [resolve_trigger_value(child, payload) for child in value]
    return value


def _payload_value(payload: dict[str, Any], path: str) -> Any:
    current: Any = payload
    for part in path.split("."):
        if not isinstance(current, dict) or part not in current:
            raise ManagedPipelineValidationError(
                f"external trigger payload is missing required binding {path!r}"
            )
        current = current[part]
    return current


__all__ = [
    "resolve_trigger_bindings",
    "resolve_trigger_value",
    "resolve_upstream_bindings",
    "resolve_validation_bindings",
    "schema_declares_path",
    "trigger_binding_paths",
    "upstream_binding_node_keys",
]
