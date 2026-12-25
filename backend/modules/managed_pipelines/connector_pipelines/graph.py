"""Graph node, trigger, and key helpers for connector-rooted pipelines."""

from __future__ import annotations

import re
import uuid
from collections.abc import Sequence
from typing import Optional

from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import (
    ManagedPipelineNodeSpec,
    ManagedPipelineNodeType,
    ManagedPipelineTriggerSpec,
    ManagedPipelineTriggerType,
)
from backend.modules.managed_pipelines.errors import ManagedPipelineConflictError
from backend.modules.managed_pipelines.validation.refs import coerce_uuid

_KEY_FRAGMENT_RE = re.compile(r"[^A-Za-z0-9]+")


def _connector_node_key(
    nodes: Sequence[ManagedPipelineNodeSpec],
    connector_id: uuid.UUID,
) -> Optional[str]:
    for node in nodes:
        if node.node_type != ManagedPipelineNodeType.CONNECTOR_SYNC.value:
            continue
        raw_connector_id = (node.config or {}).get("connector_id")
        if raw_connector_id is None:
            continue
        if coerce_uuid(raw_connector_id, "connector_id") == connector_id:
            return node.node_key
    return None


def _transform_node(
    nodes: Sequence[ManagedPipelineNodeSpec],
    transform_id: uuid.UUID,
) -> Optional[ManagedPipelineNodeSpec]:
    for node in nodes:
        if node.node_type != ManagedPipelineNodeType.TRANSFORM_RUN.value:
            continue
        raw_transform_id = (node.config or {}).get("transform_id")
        if raw_transform_id is None:
            continue
        if coerce_uuid(raw_transform_id, "transform_id") == transform_id:
            return node
    return None


def _ensure_connector_node(
    nodes: list[ManagedPipelineNodeSpec],
    *,
    connector: ConnectorConfig,
) -> tuple[str, bool]:
    existing_key = _connector_node_key(nodes, connector.id)
    if existing_key is not None:
        return existing_key, False

    existing_keys = {node.node_key for node in nodes}
    connector_fragment = _key_fragment(
        connector.display_name or connector.connector_type,
        fallback="connector",
    )
    node_key = _unique_graph_key(
        f"sync_{connector_fragment}",
        existing_keys,
    )
    nodes.append(
        ManagedPipelineNodeSpec(
            node_key=node_key,
            node_type=ManagedPipelineNodeType.CONNECTOR_SYNC.value,
            display_name=f"Sync {connector.display_name}",
            config={"connector_id": str(connector.id)},
            position={"x": 0, "y": 120 * max(0, len(nodes))},
        )
    )
    return node_key, True


def _ensure_connector_completion_trigger(
    triggers: list[ManagedPipelineTriggerSpec],
    *,
    connector: ConnectorConfig,
    connector_node_key: str,
) -> bool:
    for trigger in triggers:
        if trigger.trigger_type != ManagedPipelineTriggerType.CONNECTOR_COMPLETION.value:
            continue
        raw_connector_id = (trigger.config or {}).get("connector_id")
        if raw_connector_id is None:
            continue
        if coerce_uuid(raw_connector_id, "connector_id") == connector.id:
            return False

    existing_keys = {trigger.trigger_key for trigger in triggers}
    trigger_key = _unique_graph_key(f"after_{connector_node_key}", existing_keys)
    triggers.append(
        ManagedPipelineTriggerSpec(
            trigger_key=trigger_key,
            trigger_type=ManagedPipelineTriggerType.CONNECTOR_COMPLETION.value,
            display_name=f"After {connector.display_name} sync",
            config={"connector_id": str(connector.id)},
        )
    )
    return True


def _has_dependency(node: ManagedPipelineNodeSpec, dependency_key: str) -> bool:
    return any(dep.node_key == dependency_key for dep in node.dependencies or [])


def _key_fragment(value: str, *, fallback: str) -> str:
    fragment = _KEY_FRAGMENT_RE.sub("_", value).strip("_").lower()
    if not fragment:
        fragment = fallback
    if not fragment[0].isalpha():
        fragment = f"{fallback}_{fragment}"
    return fragment[:96]


def _unique_graph_key(base: str, existing: set[str]) -> str:
    stem = base[:128].strip("_.-") or "node"
    if not stem[0].isalpha():
        stem = f"node_{stem}"
    stem = stem[:128]
    if stem not in existing:
        existing.add(stem)
        return stem
    for suffix_number in range(2, 10_000):
        suffix = f"_{suffix_number}"
        candidate = f"{stem[: 128 - len(suffix)]}{suffix}"
        if candidate not in existing:
            existing.add(candidate)
            return candidate
    raise ManagedPipelineConflictError("could not allocate a unique pipeline key")
