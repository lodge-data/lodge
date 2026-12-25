"""Agent tool calls retain a branch checked out during the same run."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from backend.core.agent.contracts import Tool
from backend.core.agent.loop import AgentLoop
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    pin_project_branch,
    selected_branch_scope,
)
from backend.tests.core.agent.agent_loop_regression_helpers import (
    FakeClient,
    _chunk,
    _tool_call,
)


class CheckoutTool(Tool):
    def __init__(self, branch_id: uuid.UUID) -> None:
        self.branch_id = branch_id

    def name(self) -> str:
        return "control_project_branch"

    def schema(self) -> dict[str, Any]:
        return {
            "name": self.name(),
            "description": "Check out a project branch.",
            "parameters": {"type": "object", "properties": {}},
        }

    async def execute(self, tool_input: dict) -> dict[str, Any]:
        pin_project_branch(self.branch_id)
        return {
            "checked_out": True,
            "branch": {"id": str(self.branch_id), "is_main": False},
        }

    def is_read_only(self) -> bool:
        return True


class ObserveScopeTool(Tool):
    def __init__(self) -> None:
        self.observed: list[uuid.UUID | None] = []

    def name(self) -> str:
        return "observe_scope"

    def schema(self) -> dict[str, Any]:
        return {
            "name": self.name(),
            "description": "Observe the selected branch.",
            "parameters": {"type": "object", "properties": {}},
        }

    async def execute(self, tool_input: dict) -> dict[str, bool]:
        self.observed.append(current_project_branch_id())
        return {"observed": True}

    def is_read_only(self) -> bool:
        return True


@pytest.mark.asyncio
async def test_checkout_scopes_every_later_tool_call(redis_client) -> None:
    branch_id = uuid.uuid4()
    observer = ObserveScopeTool()
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[CheckoutTool(branch_id), observer],
        system_prompt="Agent test prompt",
        conversation_id=uuid.uuid4(),
    )
    loop._client = FakeClient(  # type: ignore[attr-defined]
        [
            [
                _chunk(
                    tool_call=_tool_call("call-1", "control_project_branch", '{"action":"create"}')
                )
            ],
            [_chunk(tool_call=_tool_call("call-2", "observe_scope", "{}"))],
            [_chunk(text="Done.")],
        ]
    )

    with selected_branch_scope(None):
        async for _event in loop.run([{"role": "user", "content": "create and use a branch"}]):
            pass
        assert loop._tool_branch_scope.branch_id == branch_id

    assert observer.observed == [branch_id]
