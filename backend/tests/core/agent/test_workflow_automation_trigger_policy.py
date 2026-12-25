from __future__ import annotations

from backend.core.agent.workflow_automation.graph_builder import workflow_triggers
from backend.core.agent.workflow_automation.pipeline_trigger_policy import (
    dedupe_stream_triggers,
)
from backend.models.pipelines.schemas import ManagedPipelineTriggerSpec


def test_stream_trigger_removes_duplicate_connector_completion_trigger() -> None:
    connector_id = "11111111-1111-1111-1111-111111111111"
    triggers = [
        ManagedPipelineTriggerSpec(
            trigger_key="connector_completion",
            trigger_type="connector_completion",
            display_name="After connector sync",
            config={"connector_id": connector_id},
            enabled=True,
        ),
        ManagedPipelineTriggerSpec(
            trigger_key="stream",
            trigger_type="stream",
            display_name="Live market stream",
            config={"connector_id": connector_id},
            enabled=True,
        ),
        ManagedPipelineTriggerSpec(
            trigger_key="manual",
            trigger_type="manual",
            display_name="Manual run",
            config={},
            enabled=True,
        ),
    ]
    raw_connector_nodes = [
        {
            "node_key": "coinbase",
            "node_type": "connector_sync",
            "config": {"connector_id": connector_id},
        }
    ]

    deduped = dedupe_stream_triggers(triggers, raw_connector_nodes)

    assert [trigger.trigger_type for trigger in deduped] == ["stream", "manual"]


def test_external_trigger_does_not_gain_an_unusable_manual_trigger() -> None:
    triggers = workflow_triggers(
        {
            "triggers": [
                {
                    "trigger_key": "telematics",
                    "trigger_type": "webhook",
                    "display_name": "Telematics breakdown",
                    "config": {
                        "payload_schema": {
                            "type": "object",
                            "properties": {"truck_id": {"type": "string"}},
                            "required": ["truck_id"],
                        },
                        "test_payload": {"truck_id": "truck-106"},
                    },
                }
            ]
        }
    )

    assert [(trigger.trigger_key, trigger.trigger_type) for trigger in triggers] == [
        ("telematics", "webhook")
    ]
