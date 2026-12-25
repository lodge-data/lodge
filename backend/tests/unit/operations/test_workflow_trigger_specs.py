from __future__ import annotations

import pytest

from backend.core.agent.workflow_automation.graph_builder_specs import _trigger_spec
from backend.core.agent.workflow_automation.tool_schedule import _schedule_triggers_from_payload

pytestmark = pytest.mark.unit


def test_cron_trigger_aliases_are_canonicalized_before_validation() -> None:
    spec = _trigger_spec(
        {
            "trigger_type": "cron",
            "config": {
                "cron": "0 3 * * *",
                "expression": "0 4 * * *",
                "schedule_cron": "0 5 * * *",
                "timezone": "America/Chicago",
            },
        }
    )

    assert spec.config == {
        "timezone": "America/Chicago",
        "schedule": "0 3 * * *",
    }


def test_cron_trigger_uses_top_level_schedule_alias() -> None:
    spec = _trigger_spec(
        {"trigger_type": "cron", "config": {}},
        fallback_schedule="15 9 * * 1",
    )

    assert spec.config == {"schedule": "15 9 * * 1"}


def test_schedule_only_update_drops_cron_alias_keys() -> None:
    specs = _schedule_triggers_from_payload(
        {
            "triggers": [
                {
                    "trigger_type": "schedule",
                    "config": {
                        "cron": "0 6 * * *",
                        "expression": "0 7 * * *",
                        "timezone": "UTC",
                    },
                }
            ]
        }
    )

    assert len(specs) == 1
    assert specs[0].config == {"timezone": "UTC", "schedule": "0 6 * * *"}
