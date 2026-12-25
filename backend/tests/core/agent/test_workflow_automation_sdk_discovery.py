"""Generated SDK discovery coverage for managed workflow capabilities."""

from __future__ import annotations

import json
from typing import Any

from backend.core.agent.capability_catalog import CapabilityCatalog
from backend.core.agent.contracts import Tool
from backend.core.agent.workflow_automation.tool_schema import (
    control_workflow_automation_schema,
)


class _SchemaTool(Tool):
    def name(self) -> str:
        return "control_workflow_automation"

    def schema(self) -> dict:
        return control_workflow_automation_schema(self.name())

    async def execute(self, tool_input: dict) -> Any:
        return tool_input

    def is_read_only(self) -> bool:
        return False


def test_geocode_is_discoverable_in_generated_sdk_summary() -> None:
    summaries = CapabilityCatalog([_SchemaTool()]).summaries()

    matches = [row for row in summaries if "geocod" in json.dumps(row).casefold()]

    assert [row["name"] for row in matches] == ["control_workflow_automation"]
