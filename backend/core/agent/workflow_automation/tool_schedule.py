"""Schedule-only-update detection and trigger-payload helpers for generate_workflow."""

from __future__ import annotations

from typing import Any

from backend.models.pipelines.enums import ManagedPipelineTriggerType
from backend.models.pipelines.schemas import ManagedPipelineTriggerSpec


def _is_schedule_only_update(payload: dict[str, Any]) -> bool:
    """True only for a bare re-time of an existing automation.

    The schedule fast-path (``_update_existing_schedule``) writes *only* triggers
    and ignores any node-bearing keys. A payload that carries nodes is a full
    workflow generation that happens to include a schedule (e.g. an edit that adds
    a connector and an interval trigger); it must fall through to generate_workflow
    so those nodes are not dropped. Only treat the payload as a schedule-only
    update when it specifies a schedule and carries no node content.
    """
    if _payload_has_generation_content(payload):
        return False
    return _payload_specifies_schedule(payload)


def _payload_has_generation_content(payload: dict[str, Any]) -> bool:
    return any(
        isinstance(payload.get(key), list) and payload.get(key)
        for key in (
            "connector_nodes",
            "functions",
            "agent_nodes",
            "analytics_nodes",
            "ontology_nodes",
            "writeback_nodes",
        )
    )


def _payload_specifies_schedule(payload: dict[str, Any]) -> bool:
    if str(payload.get("schedule_cron") or "").strip():
        return True
    raw_triggers = payload.get("triggers")
    if not isinstance(raw_triggers, list):
        return False
    for raw in raw_triggers:
        if not isinstance(raw, dict):
            continue
        trigger_type = str(raw.get("trigger_type") or raw.get("type") or "").strip()
        if trigger_type in {
            "schedule",
            "scheduled",
            ManagedPipelineTriggerType.CRON.value,
            ManagedPipelineTriggerType.INTERVAL.value,
        }:
            return True
    return False


def _scheduled_update_triggers(
    payload: dict[str, Any],
    existing_triggers: list,
) -> list[ManagedPipelineTriggerSpec]:
    from backend.modules.managed_pipelines.definitions.state import (
        rows_to_trigger_specs,
    )

    preserved = [
        trigger
        for trigger in rows_to_trigger_specs(existing_triggers)
        if trigger.trigger_type
        not in {
            ManagedPipelineTriggerType.CRON.value,
            ManagedPipelineTriggerType.INTERVAL.value,
        }
    ]
    if not any(
        trigger.trigger_type == ManagedPipelineTriggerType.MANUAL.value
        for trigger in preserved
    ):
        preserved.insert(
            0,
            ManagedPipelineTriggerSpec(
                trigger_key="manual",
                trigger_type=ManagedPipelineTriggerType.MANUAL.value,
                display_name="Manual run",
                config={},
                enabled=True,
            ),
        )
    return [*preserved, *_schedule_triggers_from_payload(payload)]


def _schedule_triggers_from_payload(payload: dict[str, Any]) -> list[ManagedPipelineTriggerSpec]:
    raw_triggers = payload.get("triggers")
    specs: list[ManagedPipelineTriggerSpec] = []
    if isinstance(raw_triggers, list):
        for index, raw in enumerate(raw_triggers):
            if not isinstance(raw, dict):
                raise ValueError(f"triggers[{index}] must be an object")
            trigger_type = str(raw.get("trigger_type") or raw.get("type") or "").strip()
            if trigger_type in {"schedule", "scheduled"}:
                trigger_type = ManagedPipelineTriggerType.CRON.value
            if trigger_type not in {
                ManagedPipelineTriggerType.CRON.value,
                ManagedPipelineTriggerType.INTERVAL.value,
            }:
                continue
            raw_config = raw.get("config")
            config: dict[str, Any] = dict(raw_config) if isinstance(raw_config, dict) else {}
            if trigger_type == ManagedPipelineTriggerType.CRON.value:
                schedule = _first_nonempty(
                    config.get("schedule"),
                    config.get("cron"),
                    config.get("expression"),
                    config.get("schedule_cron"),
                    raw.get("schedule_cron"),
                    payload.get("schedule_cron"),
                )
                if not schedule:
                    raise ValueError("cron trigger requires config.schedule")
                config = {
                    key: value
                    for key, value in config.items()
                    if key not in {"cron", "expression", "schedule_cron"}
                }
                config["schedule"] = schedule
            specs.append(
                ManagedPipelineTriggerSpec(
                    trigger_key=str(raw.get("trigger_key") or "schedule"),
                    trigger_type=trigger_type,
                    display_name=raw.get("display_name") or "Scheduled run",
                    config=config,
                    enabled=bool(raw.get("enabled", True)),
                )
            )
    schedule = str(payload.get("schedule_cron") or "").strip()
    if schedule and not specs:
        specs.append(
            ManagedPipelineTriggerSpec(
                trigger_key="schedule",
                trigger_type=ManagedPipelineTriggerType.CRON.value,
                display_name="Scheduled run",
                config={"schedule": schedule},
                enabled=True,
            )
        )
    return specs


def _first_nonempty(*values: Any) -> str:
    for value in values:
        text = str(value or "").strip()
        if text:
            return text
    return ""
