"""Preserve node-owned connector settings during agent workflow edits."""

from __future__ import annotations

from typing import Any


def hydrate_connector_node_settings_from_existing_definition(
    session,
    *,
    definition,
    payload: dict[str, Any],
) -> None:
    from backend.modules.managed_pipelines import definition_to_parts

    nodes, _triggers = definition_to_parts(session, definition)
    connector_config_by_node_key: dict[str, dict[str, Any]] = {}
    connector_config_by_connector_id: dict[str, dict[str, Any] | None] = {}
    for node in nodes:
        if node.node_type != "connector_sync" or not isinstance(node.config, dict):
            continue
        node_connector_config = node.config.get("connector_config")
        if not isinstance(node_connector_config, dict) or not node_connector_config:
            continue
        copied_config = dict(node_connector_config)
        connector_config_by_node_key[node.node_key] = copied_config
        connector_id = node.config.get("connector_id")
        if connector_id:
            connector_id_key = str(connector_id)
            existing_config = connector_config_by_connector_id.get(connector_id_key)
            if existing_config is None and connector_id_key in connector_config_by_connector_id:
                continue
            if existing_config is not None and existing_config != copied_config:
                connector_config_by_connector_id[connector_id_key] = None
            else:
                connector_config_by_connector_id[connector_id_key] = copied_config

    for raw_node in payload.get("connector_nodes") or []:
        if not isinstance(raw_node, dict):
            continue
        config = raw_node.get("config")
        if not isinstance(config, dict):
            continue
        existing_node_config = config.get("connector_config")
        if isinstance(existing_node_config, dict) and existing_node_config:
            continue
        node_key = str(raw_node.get("node_key") or "").strip()
        inherited_config = connector_config_by_node_key.get(node_key)
        connector_id = config.get("connector_id")
        if inherited_config is None and connector_id:
            inherited_config = connector_config_by_connector_id.get(str(connector_id))
        if inherited_config:
            config["connector_config"] = dict(inherited_config)
