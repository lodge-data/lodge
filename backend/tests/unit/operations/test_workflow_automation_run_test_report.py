"""A scenario run's verdict has to reach the agent that started it.

``runs/finalization.py`` decides the run's terminal status from the scenario
report, so a serialization that drops the report leaves the agent able to see
that assertions failed but not which ones -- which is the only part it can act
on.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from backend.core.agent.workflow_automation.tool_query_support import (
    _serialize_run_with_nodes,
)

pytestmark = pytest.mark.unit


class _FakeRun:
    def __init__(self, aggregate_counts: Any) -> None:
        self.id = uuid.uuid4()
        self.status = "failed"
        self.project_branch_id = None
        self.terminal_error_summary = "1 of 2 business outcome assertions failed"
        self.started_at = None
        self.completed_at = None
        self.aggregate_counts = aggregate_counts


class _FakeSession:
    def exec(self, _statement: Any) -> Any:
        class _Result:
            def all(self) -> list[Any]:
                return []

        return _Result()


def test_the_scenario_report_reaches_the_agent() -> None:
    report = {
        "scenario_id": "nightly-smoke",
        "passed": False,
        "assertions_failed": 1,
        "results": [
            {"label": "report produced a row", "passed": False, "expected": 1, "actual": 0}
        ],
    }

    serialized = _serialize_run_with_nodes(_FakeSession(), _FakeRun({"test_report": report}))

    assert serialized["test_report"] == report


def test_a_run_with_no_scenario_reports_none() -> None:
    """An ordinary live run must not grow a misleading empty report."""
    assert _serialize_run_with_nodes(_FakeSession(), _FakeRun({}))["test_report"] is None
    assert _serialize_run_with_nodes(_FakeSession(), _FakeRun(None))["test_report"] is None
