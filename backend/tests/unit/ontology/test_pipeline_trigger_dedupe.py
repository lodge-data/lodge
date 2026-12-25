"""Unit tests for deduplicating identical pipeline schedule and completion triggers."""

from __future__ import annotations

from backend.models.pipelines import ManagedPipelineTriggerSpec, ManagedPipelineTriggerType
from backend.modules.managed_pipelines.definitions.triggers import (
    deduplicate_triggers,
    scope_legacy_schedules,
)


def test_deduplicate_triggers_collapses_identical_schedules_preferring_enabled() -> None:
    triggers = [
        ManagedPipelineTriggerSpec(
            trigger_key="interval_disabled_1",
            trigger_type=ManagedPipelineTriggerType.INTERVAL.value,
            config={"interval_minutes": 60},
            enabled=False,
        ),
        ManagedPipelineTriggerSpec(
            trigger_key="interval_enabled",
            trigger_type=ManagedPipelineTriggerType.INTERVAL.value,
            config={"interval_minutes": 60},
            enabled=True,
        ),
        ManagedPipelineTriggerSpec(
            trigger_key="interval_disabled_2",
            trigger_type=ManagedPipelineTriggerType.INTERVAL.value,
            config={"interval_minutes": 60},
            enabled=False,
        ),
        ManagedPipelineTriggerSpec(
            trigger_key="interval_other",
            trigger_type=ManagedPipelineTriggerType.INTERVAL.value,
            config={"interval_minutes": 15},
            enabled=True,
        ),
        ManagedPipelineTriggerSpec(
            trigger_key="after_conn_1",
            trigger_type=ManagedPipelineTriggerType.CONNECTOR_COMPLETION.value,
            config={"connector_id": "abc"},
            enabled=True,
        ),
        ManagedPipelineTriggerSpec(
            trigger_key="after_conn_dup",
            trigger_type=ManagedPipelineTriggerType.CONNECTOR_COMPLETION.value,
            config={"connector_id": "abc"},
            enabled=True,
        ),
        ManagedPipelineTriggerSpec(
            trigger_key="webhook_a",
            trigger_type=ManagedPipelineTriggerType.WEBHOOK.value,
            config={},
            enabled=True,
        ),
        ManagedPipelineTriggerSpec(
            trigger_key="webhook_b",
            trigger_type=ManagedPipelineTriggerType.WEBHOOK.value,
            config={},
            enabled=True,
        ),
    ]

    deduped = deduplicate_triggers(triggers)

    keys = [t.trigger_key for t in deduped]
    assert keys == ["interval_enabled", "interval_other", "after_conn_1", "webhook_a", "webhook_b"]
    assert deduped[0].enabled is True


def test_scope_legacy_schedules_deduplicates_after_scoping() -> None:
    triggers = [
        ManagedPipelineTriggerSpec(
            trigger_key="cron_1",
            trigger_type=ManagedPipelineTriggerType.CRON.value,
            config={"schedule": "0 6 * * *", "timezone": "UTC"},
            enabled=True,
        ),
        ManagedPipelineTriggerSpec(
            trigger_key="cron_2",
            trigger_type=ManagedPipelineTriggerType.CRON.value,
            config={"timezone": "UTC", "schedule": "0 6 * * *"},
            enabled=False,
        ),
    ]

    result = scope_legacy_schedules(triggers, [])
    assert len(result) == 1
    assert result[0].trigger_key == "cron_1"
