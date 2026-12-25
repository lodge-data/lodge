"""Payload normalization for Automation Builder pipeline generation."""

from __future__ import annotations

from typing import Any

from backend.models.pipelines.enums import ManagedPipelineNodeType


def normalize_generation_payload(payload: dict[str, Any]) -> dict[str, Any]:
    normalized = dict(payload)
    normalized["connector_nodes"] = [
        _normalize_connector_node(raw, index)
        for index, raw in enumerate(payload.get("connector_nodes") or [])
    ]
    normalized["writeback_nodes"] = [
        _normalize_boundary_node(raw, index, "writeback_nodes")
        for index, raw in enumerate(payload.get("writeback_nodes") or [])
    ]
    normalized["analytics_nodes"] = [
        _normalize_analytics_node(raw, index)
        for index, raw in enumerate(payload.get("analytics_nodes") or [])
    ]
    normalized["agent_nodes"] = [
        _normalize_agent_node(raw, index)
        for index, raw in enumerate(payload.get("agent_nodes") or [])
    ]
    normalized["ontology_nodes"] = [
        _normalize_boundary_node(raw, index, "ontology_nodes")
        for index, raw in enumerate(payload.get("ontology_nodes") or [])
    ]
    if isinstance(payload.get("triggers"), list):
        normalized["triggers"] = [
            _normalize_trigger(raw, index) for index, raw in enumerate(payload["triggers"])
        ]
    return normalized


def _normalize_connector_node(raw: Any, index: int) -> dict[str, Any]:
    node = _normalize_boundary_node(raw, index, "connector_nodes")
    # _normalize_boundary_node may have stored a None/empty node_type when
    # the agent shorthand shape omits it; ``setdefault`` would keep that
    # falsy value, so assign explicitly.
    if not node.get("node_type"):
        node["node_type"] = ManagedPipelineNodeType.CONNECTOR_SYNC.value
    config = dict(node.get("config") or {})
    for key in ("connector_id", "connector_type"):
        if raw.get(key) is not None and config.get(key) is None:
            config[key] = raw[key]
    node["config"] = config
    return node


def _normalize_agent_node(raw: Any, index: int) -> dict[str, Any]:
    from backend.core.agent.workflow_automation.graph_builder import agent_node_key

    if not isinstance(raw, dict):
        raise ValueError(f"agent_nodes[{index}] must be an object")
    node = dict(raw)
    if not str(node.get("node_key") or "").strip():
        node["node_key"] = agent_node_key(str(node.get("key") or node.get("name") or "agent"))
    if not str(node.get("goal_prompt") or "").strip() and node.get("instructions"):
        node["goal_prompt"] = node["instructions"]
    node["node_type"] = ManagedPipelineNodeType.AGENT_RUN.value
    return node


def _normalize_analytics_node(raw: Any, index: int) -> dict[str, Any]:
    node = _normalize_boundary_node(raw, index, "analytics_nodes")
    if not node.get("node_type"):
        node["node_type"] = ManagedPipelineNodeType.STREAM_ANALYTICS.value
    config = dict(node.get("config") or {})
    for key in (
        "entity_column",
        "time_column",
        "value_column",
        "window_size",
        "zscore_threshold",
        "drift_threshold",
        "progress_every_rows",
        "static_input_assets",
        "include_risk_feed",
        "risk_feed_limit",
        "include_divergence_feed",
        "divergence_reference_entities",
        "divergence_feed_limit",
        "include_surveillance_feed",
        "expected_entities",
        "stale_after_seconds",
        "quiet_period_seconds",
        "duplicate_key_columns",
    ):
        if raw.get(key) is not None and config.get(key) is None:
            config[key] = raw[key]
    node["config"] = config
    return node


def _normalize_boundary_node(raw: Any, index: int, field: str) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"{field}[{index}] must be an object")
    node = dict(raw)
    if not node.get("node_type"):
        raw_type = node.get("type") or node.get("writeback_type")
        if field == "writeback_nodes":
            raw_type = raw_type or node.get("kind")
            raw_type = raw_type or node.get("destination")
            raw_type = raw_type or node.get("destination_kind")
            normalized_type = str(raw_type or "").strip().lower()
            if normalized_type in {
                "datatable",
                "datatable_writeback",
                "data_table",
                "data_table_writeback",
                "log",
                "project_table",
                "table",
                "table_writeback",
                "dashboard_table",
                "dashboard_table_writeback",
                "spreadsheet",
                "spreadsheet_writeback",
                "writeback",
            }:
                raw_type = ManagedPipelineNodeType.DATATABLE_MATERIALIZATION.value
            elif normalized_type in {"alert", "email", "notification", "notify"}:
                raw_type = ManagedPipelineNodeType.NOTIFICATION.value
            elif normalized_type in {"webhook", "external_webhook"}:
                raw_type = ManagedPipelineNodeType.EXTERNAL_WEBHOOK.value
        node["node_type"] = raw_type
    if not str(node.get("node_key") or "").strip():
        raw_key = node.get("key") or node.get("name") or node.get("display_name")
        node["node_key"] = _default_node_key(raw_key, f"{field[:-1]}-{index + 1}")
    if node.get("display_name") is None and node.get("name") is not None:
        node["display_name"] = node["name"]
    config = node.get("config")
    if config is None:
        settings = node.get("settings")
        node["config"] = dict(settings) if isinstance(settings, dict) else {}
    elif not isinstance(config, dict):
        raise ValueError(f"{field}[{index}].config must be an object")
    if field == "writeback_nodes":
        _disable_unconfigured_delivery_node(node)
    return node


def _normalize_trigger(raw: Any, index: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError(f"triggers[{index}] must be an object")
    trigger = dict(raw)
    if not trigger.get("trigger_type") and trigger.get("type"):
        trigger["trigger_type"] = trigger["type"]
    if trigger.get("trigger_type") in {"schedule", "scheduled"}:
        trigger["trigger_type"] = "cron"
    if trigger.get("trigger_type") in {
        "connector_stream",
        "live_stream",
        "market_stream",
        "websocket",
        "websocket_stream",
    }:
        trigger["trigger_type"] = "stream"
    if trigger.get("schedule_cron") and not trigger.get("config"):
        trigger["config"] = {"schedule": trigger["schedule_cron"]}
    return trigger


def _disable_unconfigured_delivery_node(node: dict[str, Any]) -> None:
    node_type = str(node.get("node_type") or "")
    raw_config = node.get("config")
    config: dict[str, Any] = raw_config if isinstance(raw_config, dict) else {}
    raw_destination = str(config.get("delivery_destination") or "").strip()
    slack = config.get("destination") == "slack"
    # A Slack destination may be a channel or user ID; only email needs an "@".
    invalid_destination = bool(raw_destination) and not slack and "@" not in raw_destination
    if invalid_destination:
        # Build-don't-block: a made-up destination (e.g. a role name) becomes
        # the same disabled placeholder as a missing one; the operator fills
        # in the real address in the inspector.
        config.pop("delivery_destination", None)
    missing_target = (
        (
            node_type == ManagedPipelineNodeType.NOTIFICATION.value
            and not config.get("channel_id")
            and not config.get("delivery_destination")
            and config.get("destination") != "in_app"
        )
        or (
            node_type == ManagedPipelineNodeType.NOTIFICATION.value
            and slack
            and not config.get("connector_id")
        )
        or (
            node_type == ManagedPipelineNodeType.EXTERNAL_WEBHOOK.value
            and not config.get("webhook_subscription_id")
        )
    )
    if missing_target:
        node["enabled"] = False
        config["configuration_required"] = True
        if node_type == ManagedPipelineNodeType.NOTIFICATION.value:
            missing = (
                "connector_id"
                if slack and config.get("delivery_destination")
                else "delivery_destination"
            )
            config.setdefault("missing_config", missing)
        else:
            config.setdefault("missing_config", "webhook_destination")
        node["config"] = config


def _default_node_key(raw: Any, fallback: str) -> str:
    value = str(raw or fallback).strip()
    safe = "".join(char if char.isalnum() or char in "_.-" else "-" for char in value)
    if not safe or not safe[0].isalpha():
        safe = f"node-{safe or fallback}"
    return safe[:128]
