"""Managed-pipeline trigger helpers for generated automation workflows."""

from __future__ import annotations

from typing import Any

from backend.models.pipelines.enums import ManagedPipelineTriggerType
from backend.models.pipelines.schemas import ManagedPipelineTriggerSpec


def ensure_connector_completion_triggers(
    triggers: list[ManagedPipelineTriggerSpec],
    raw_connector_nodes: list[Any],
) -> None:
    connector_ids = _connector_ids(raw_connector_nodes)
    if len(connector_ids) == 1:
        for trigger in triggers:
            if trigger.trigger_type not in {
                ManagedPipelineTriggerType.CONNECTOR_COMPLETION.value,
                ManagedPipelineTriggerType.CONNECTOR_EVENT.value,
                ManagedPipelineTriggerType.STREAM.value,
            }:
                continue
            trigger_config = dict(trigger.config or {})
            if not trigger_config.get("connector_id"):
                trigger_config["connector_id"] = connector_ids[0]
                trigger.config = trigger_config
    existing_ids = {
        str((trigger.config or {}).get("connector_id"))
        for trigger in triggers
        if trigger.trigger_type == ManagedPipelineTriggerType.CONNECTOR_COMPLETION.value
        and (trigger.config or {}).get("connector_id")
    }
    stream_ids = {
        str((trigger.config or {}).get("connector_id"))
        for trigger in triggers
        if trigger.trigger_type == ManagedPipelineTriggerType.STREAM.value
        and (trigger.config or {}).get("connector_id")
    }
    existing_keys = {trigger.trigger_key for trigger in triggers}
    for raw in raw_connector_nodes:
        if not isinstance(raw, dict) or raw.get("node_type") != "connector_sync":
            continue
        raw_config = raw.get("config")
        config: dict[str, Any] = raw_config if isinstance(raw_config, dict) else {}
        connector_id = str(config.get("connector_id") or "").strip()
        if not connector_id or connector_id in existing_ids or connector_id in stream_ids:
            continue
        node_key = _node_key(str(raw.get("node_key") or connector_id))
        trigger_key = _unique_key(f"after-{node_key}", existing_keys)
        triggers.append(
            ManagedPipelineTriggerSpec(
                trigger_key=trigger_key,
                trigger_type=ManagedPipelineTriggerType.CONNECTOR_COMPLETION.value,
                display_name=f"After {raw.get('display_name') or node_key}",
                config={"connector_id": connector_id},
                enabled=True,
            )
        )
        existing_ids.add(connector_id)
        existing_keys.add(trigger_key)


def dedupe_stream_triggers(
    triggers: list[ManagedPipelineTriggerSpec],
    raw_connector_nodes: list[Any],
) -> list[ManagedPipelineTriggerSpec]:
    """Keep one stream trigger per connector after connector ids are normalized."""

    connector_ids = _connector_ids(raw_connector_nodes)
    stream_connector_ids = _stream_connector_ids(triggers, connector_ids)
    seen_stream_connector_ids: set[str] = set()
    deduped: list[ManagedPipelineTriggerSpec] = []
    existing_keys = {trigger.trigger_key for trigger in triggers}
    for trigger in triggers:
        if trigger.trigger_type == ManagedPipelineTriggerType.CONNECTOR_COMPLETION.value:
            config = dict(trigger.config or {})
            connector_id = str(config.get("connector_id") or "").strip()
            if not connector_id and len(connector_ids) == 1:
                connector_id = connector_ids[0]
            if connector_id and connector_id in stream_connector_ids:
                continue
        if trigger.trigger_type != ManagedPipelineTriggerType.STREAM.value:
            deduped.append(trigger)
            continue
        config = dict(trigger.config or {})
        connector_id = str(config.get("connector_id") or "").strip()
        if not connector_id and len(connector_ids) == 1:
            connector_id = connector_ids[0]
            config["connector_id"] = connector_id
            trigger.config = config
        if connector_id and connector_id in seen_stream_connector_ids:
            continue
        if connector_id:
            seen_stream_connector_ids.add(connector_id)
            trigger.trigger_key = _canonical_stream_trigger_key(
                connector_id,
                existing_keys=existing_keys,
                current_key=trigger.trigger_key,
            )
        deduped.append(trigger)
    return deduped


def _stream_connector_ids(
    triggers: list[ManagedPipelineTriggerSpec],
    connector_ids: list[str],
) -> set[str]:
    stream_connector_ids: set[str] = set()
    for trigger in triggers:
        if trigger.trigger_type != ManagedPipelineTriggerType.STREAM.value:
            continue
        config = dict(trigger.config or {})
        connector_id = str(config.get("connector_id") or "").strip()
        if not connector_id and len(connector_ids) == 1:
            connector_id = connector_ids[0]
        if connector_id:
            stream_connector_ids.add(connector_id)
    return stream_connector_ids


def _connector_ids(raw_connector_nodes: list[Any]) -> list[str]:
    ids: list[str] = []
    for raw in raw_connector_nodes:
        if not isinstance(raw, dict) or raw.get("node_type") != "connector_sync":
            continue
        raw_config = raw.get("config")
        config: dict[str, Any] = raw_config if isinstance(raw_config, dict) else {}
        connector_id = str(config.get("connector_id") or "").strip()
        if connector_id and connector_id not in ids:
            ids.append(connector_id)
    return ids


def _node_key(value: str) -> str:
    safe = "".join(char if char.isalnum() or char in "_.-" else "-" for char in value.strip())
    if not safe or not safe[0].isalpha():
        safe = f"connector-{safe or 'sync'}"
    return safe[:96]


def _unique_key(base: str, existing: set[str]) -> str:
    key = base[:128]
    suffix = 2
    while key in existing:
        trimmed = base[: max(1, 128 - len(str(suffix)) - 1)]
        key = f"{trimmed}-{suffix}"
        suffix += 1
    return key


def _canonical_stream_trigger_key(
    connector_id: str,
    *,
    existing_keys: set[str],
    current_key: str,
) -> str:
    base = _node_key(f"stream-{connector_id}")
    if current_key == base:
        return current_key
    available_keys = set(existing_keys)
    available_keys.discard(current_key)
    return _unique_key(base, available_keys)
