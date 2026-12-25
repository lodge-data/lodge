"""Validate explicitly authored streaming workflow structure.

Streaming requirements come from trigger and node types in the generated
payload. Operator prose is never classified or routed here.
"""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.agent.workflow_automation.generation_helpers import _dict_if_present
from backend.models.projects.projects import Project


def _validate_stream_workflow_fit(
    session,
    *,
    project: Project,
    payload: dict[str, Any],
    existing_nodes: list[Any] | None = None,
    existing_triggers: list[Any] | None = None,
) -> None:
    """Validate stream graphs from their explicit structure, not prompt text."""

    connector_nodes = _merged_graph_items(
        existing_nodes or [],
        payload.get("connector_nodes") or [],
        key_name="node_key",
        include_existing=lambda item: _item_value(item, "node_type") == "connector_sync",
    )
    analytics_nodes = _merged_graph_items(
        existing_nodes or [],
        payload.get("analytics_nodes") or [],
        key_name="node_key",
        include_existing=lambda item: _item_value(item, "node_type") == "stream_analytics",
    )
    triggers = _merged_graph_items(
        existing_triggers or [],
        payload.get("triggers") or [],
        key_name="trigger_key",
    )

    stream_triggers = [
        raw for raw in triggers if _item_value(raw, "trigger_type", "type") == "stream"
    ]
    stream_analytics = [
        raw
        for raw in analytics_nodes
        if _item_value(raw, "node_type", "type") == "stream_analytics"
    ]
    if not stream_triggers and not stream_analytics:
        return
    if stream_analytics and not stream_triggers:
        raise ValueError(
            "Workflows containing stream_analytics nodes must include at least one "
            "trigger with trigger_type='stream'."
        )

    connector_types = _connector_types_by_node(
        session,
        project=project,
        nodes=connector_nodes,
    )
    streaming_node_keys = {
        node_key
        for node_key, connector_type in connector_types.items()
        if _connector_type_supports_streaming(connector_type)
    }
    if not streaming_node_keys:
        raise ValueError(
            "Workflows with stream triggers must include a connector node whose "
            "registered connector type supports streaming."
        )

    connector_ids_by_key = {
        node_key: str(_item_config(raw).get("connector_id") or "")
        for raw in connector_nodes
        if (node_key := _item_value(raw, "node_key")) in streaming_node_keys
    }
    streaming_connector_ids = {
        connector_id for connector_id in connector_ids_by_key.values() if connector_id
    }
    for trigger in stream_triggers:
        connector_id = str(_item_config(trigger).get("connector_id") or "")
        if not connector_id:
            if len(streaming_connector_ids) == 1:
                continue
            raise ValueError(
                "Stream triggers must set config.connector_id when the workflow "
                "contains more than one stream-capable connector."
            )
        if connector_id not in streaming_connector_ids:
            raise ValueError(
                "Stream trigger config.connector_id must reference a stream-capable "
                "connector node in the workflow."
            )


def _merged_graph_items(
    existing: list[Any],
    incoming: list[Any],
    *,
    key_name: str,
    include_existing=lambda _item: True,
) -> list[Any]:
    merged: dict[str, Any] = {}
    unkeyed: list[Any] = []
    for item in existing:
        if not include_existing(item):
            continue
        key = _item_value(item, key_name)
        if key:
            merged[key] = item
        else:
            unkeyed.append(item)
    for item in incoming:
        if not isinstance(item, dict):
            continue
        key = _item_value(item, key_name)
        if key:
            merged[key] = item
        else:
            unkeyed.append(item)
    return [*merged.values(), *unkeyed]


def _item_value(item: Any, *names: str) -> str:
    for name in names:
        if isinstance(item, dict):
            value = item.get(name)
        else:
            value = getattr(item, name, None)
        if value is not None:
            return str(value).strip()
    return ""


def _item_config(item: Any) -> dict[str, Any]:
    if isinstance(item, dict):
        return _dict_if_present(item.get("config"))
    return _dict_if_present(getattr(item, "config", None))


def _connector_types_by_node(
    session,
    *,
    project: Project,
    nodes: list[Any],
) -> dict[str, str]:
    from backend.models.connectors.configs import ConnectorConfig

    connector_types: dict[str, str] = {}
    for raw in nodes:
        node_key = _item_value(raw, "node_key")
        config = _item_config(raw)
        connector_type = str(config.get("connector_type") or "")
        if isinstance(raw, dict):
            connector_type = connector_type or str(raw.get("connector_type") or "")
        connector_id = config.get("connector_id")
        if connector_id and not connector_type:
            try:
                connector_uuid = uuid.UUID(str(connector_id))
            except (TypeError, ValueError):
                connector_uuid = None
            if connector_uuid is not None:
                connector = session.get(ConnectorConfig, connector_uuid)
                if (
                    connector is not None
                    and connector.project_id == project.id
                    and connector.tenant_id == project.tenant_id
                ):
                    connector_type = connector.connector_type
        if node_key and connector_type:
            connector_types[node_key] = connector_type
    return connector_types


def _connector_type_supports_streaming(connector_type: str) -> bool:
    from backend.core.connectors.sources import SourceRegistry
    from backend.core.connectors.sources.registry import SourceRegistryError

    try:
        source_cls = SourceRegistry.get(connector_type)
    except SourceRegistryError:
        return False
    features = source_cls.spec().features
    trigger_modes = features.get("trigger_modes")
    return bool(features.get("supports_streaming")) or (
        isinstance(trigger_modes, list) and "stream" in trigger_modes
    )
