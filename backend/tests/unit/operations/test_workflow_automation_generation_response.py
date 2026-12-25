"""_generation_response accepts pre-commit SimpleNamespace snapshots.

The generation path snapshots nodes/triggers into SimpleNamespace objects before
the commit so the post-commit response build never re-SELECTs expired ORM rows
(which raises ObjectDeletedError when a concurrent delete/cascade removed the
row). These tests prove the serializers work against the snapshot shape.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from backend.core.agent.workflow_automation.generation import (
    _generation_response,
    _generation_trigger_summary,
)


def _definition() -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        name="Outreach pipeline",
        triggers_enabled=True,
        active_version=1,
        test_scenarios=[],
        project_id=uuid.uuid4(),
    )


def test_generation_response_serializes_simple_namespace_nodes_and_triggers() -> None:
    db_nodes = [
        SimpleNamespace(
            node_key="compile",
            node_type="function_run",
            display_name="Compile",
            config={"x": 1},
            dependencies=["sync"],
            enabled=True,
        )
    ]
    db_triggers = [
        SimpleNamespace(
            trigger_key="manual",
            trigger_type="manual",
            display_name="Manual",
            config={},
            enabled=True,
        ),
        SimpleNamespace(
            trigger_key="cron1",
            trigger_type="cron",
            display_name="Daily",
            config={"schedule": "0 9 * * *"},
            enabled=True,
        ),
    ]

    response = _generation_response(
        definition=_definition(),
        functions={},
        agent_tasks={},
        package_requests=[],
        db_nodes=db_nodes,
        db_triggers=db_triggers,
        conversation_id=uuid.uuid4(),
        setup_requirements=[],
    )

    assert response["nodes"] == [
        {
            "node_key": "compile",
            "node_type": "function_run",
            "display_name": "Compile",
            "config": {"x": 1},
            "dependencies": ["sync"],
            "enabled": True,
        }
    ]
    assert response["triggers"] == [
        {
            "trigger_key": "manual",
            "trigger_type": "manual",
            "display_name": "Manual",
            "config": {},
            "enabled": True,
        },
        {
            "trigger_key": "cron1",
            "trigger_type": "cron",
            "display_name": "Daily",
            "config": {"schedule": "0 9 * * *"},
            "enabled": True,
        },
    ]
    summary = response["managed_pipeline"]["trigger_summary"]
    assert summary["counts_by_type"] == {"manual": 1, "cron": 1}
    assert summary["has_schedule_triggers"] is True
    assert summary["has_stream_triggers"] is False


def test_generation_trigger_summary_counts_simple_namespace_triggers() -> None:
    db_triggers = [
        SimpleNamespace(trigger_type="stream"),
        SimpleNamespace(trigger_type="stream"),
        SimpleNamespace(trigger_type="manual"),
    ]

    summary = _generation_trigger_summary(db_triggers)

    assert summary["counts_by_type"] == {"stream": 2, "manual": 1}
    assert summary["has_stream_triggers"] is True
    assert summary["has_schedule_triggers"] is False
    assert summary["schedule_summary"] == (
        "not scheduled; uses stream/manual triggers only"
    )
