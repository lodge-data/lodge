"""A nested preview request must reach the browser before the shell finishes."""

from __future__ import annotations

import asyncio
from contextlib import aclosing
from pathlib import Path
from typing import Any

import pytest

from backend.core.agent.contracts import AgentInvocationContext, Tool
from backend.core.agent.loop import AgentLoop
from backend.core.agent.permissions import ToolPreview
from backend.core.agent.provenance import provenance_marker
from backend.core.agent.shell_runtime.broker import CapabilityBroker
from backend.tests.core.agent.agent_loop_regression_helpers import FakeClient, _chunk, _tool_call


class PreviewTool(Tool):
    def __init__(self, result: dict[str, Any]) -> None:
        self.result = result

    def name(self) -> str:
        return "control_app_workspace"

    def schema(self) -> dict:
        return {"name": self.name(), "description": "control app", "parameters": {"type": "object"}}

    def is_read_only(self) -> bool:
        return True

    async def execute(self, tool_input: dict) -> dict:
        return self.result


def _preview_result() -> dict[str, Any]:
    return provenance_marker(
        {
            "action": "run_preview",
            "render_hint": "app_workspace_command",
            "command": {"action": "run_preview", "workspace_revision": 4},
        },
        records=1,
    )


def test_broker_relays_only_authorized_real_preview_results(tmp_path: Path) -> None:
    events: list[tuple] = []
    context = AgentInvocationContext(
        None,
        None,
        "execute_shell",
        "parent",
        1,
        nested_tool_event_sink=lambda *args: events.append(args),
    )
    tool = PreviewTool(_preview_result())
    broker = CapabilityBroker(socket_path=tmp_path / "sock", tools=[tool], context=context)
    broker._dispatch(
        {"action": "call", "name": tool.name(), "arguments": {"action": "run_preview"}}
    )
    assert len(events) == 1
    assert events[0][0] == "control_app_workspace"
    assert events[0][1].startswith("parent-control_app_workspace-")
    assert events[0][2]["command"]["workspace_revision"] == 4
    assert "_provenance" not in events[0][2]

    broker._dispatch(
        {"action": "call", "name": tool.name(), "arguments": {"action": "apply_patch"}}
    )
    broker._dispatch(
        {
            "action": "call",
            "name": tool.name(),
            "arguments": {"action": "apply_patch", "run_after": True},
        }
    )
    assert len(events) == 2
    tool.result = {**_preview_result(), "error": "refused"}
    broker._dispatch(
        {"action": "call", "name": tool.name(), "arguments": {"action": "run_preview"}}
    )
    tool.result = {"render_hint": "app_workspace_command", "command": {"action": "run_preview"}}
    broker._dispatch(
        {"action": "call", "name": tool.name(), "arguments": {"action": "run_preview"}}
    )
    assert len(events) == 2


class WaitingShell(Tool):
    def __init__(self, socket_path: Path) -> None:
        self.socket_path = socket_path
        self.finished = asyncio.Event()
        self.cancelled = asyncio.Event()

    def name(self) -> str:
        return "execute_shell"

    def schema(self) -> dict:
        return {"name": self.name(), "description": "shell", "parameters": {"type": "object"}}

    def is_read_only(self) -> bool:
        return True

    async def execute(self, tool_input: dict) -> dict:
        assert self._invocation_context is not None
        preview = PreviewTool(_preview_result())
        broker = CapabilityBroker(
            socket_path=self.socket_path, tools=[preview], context=self._invocation_context
        )
        await asyncio.to_thread(
            broker._dispatch,
            {
                "action": "call",
                "name": preview.name(),
                "arguments": {"action": "run_preview"},
            },
        )
        try:
            await self.finished.wait()
        except asyncio.CancelledError:
            self.cancelled.set()
            raise
        return {"ok": True}


@pytest.mark.asyncio
async def test_loop_streams_nested_result_before_shell_finishes_and_cancels_it(
    tmp_path: Path,
) -> None:
    tool = WaitingShell(tmp_path / "sock")
    loop = AgentLoop(api_key="test", model="test-model", tools=[tool], system_prompt="Test")
    loop._client = FakeClient([[_chunk(tool_call=_tool_call("shell-1", tool.name(), "{}"))]])
    async with aclosing(loop.run([{"role": "user", "content": "go"}])) as events:
        async for event in events:
            if event.type == "tool_result" and event.data.get("tool") == "control_app_workspace":
                assert event.data["result"]["command"]["workspace_revision"] == 4
                assert not tool.finished.is_set()
                break
        else:
            pytest.fail("nested result was not streamed")
    assert tool.cancelled.is_set()


def test_broker_does_not_emit_blocked_preview(tmp_path: Path) -> None:
    class MutatingPreview(PreviewTool):
        def mutation_kind(self, tool_input: dict) -> str:
            return "asset_state"

        def preview(self, tool_input: dict) -> ToolPreview:
            return ToolPreview(summary="Run preview", subject="app:1")

    events: list[tuple] = []
    context = AgentInvocationContext(
        None,
        None,
        "execute_shell",
        "parent",
        1,
        permission_mode="plan",
        nested_tool_event_sink=lambda *args: events.append(args),
    )
    tool = MutatingPreview(_preview_result())
    broker = CapabilityBroker(socket_path=tmp_path / "sock", tools=[tool], context=context)
    with pytest.raises(PermissionError, match="plan mode"):
        broker._dispatch(
            {"action": "call", "name": tool.name(), "arguments": {"action": "run_preview"}}
        )
    assert events == []


@pytest.mark.asyncio
async def test_relay_drains_fast_results_and_propagates_failure() -> None:
    from backend.core.agent.loop.nested_events import NestedEvents

    relay = NestedEvents()

    async def quick() -> str:
        relay.emit("control_app_workspace", "one", {"command": {"action": "run_preview"}})
        return "done"

    events = [event async for event in relay.run(quick())]
    assert [event.data["tool_call_id"] for event in events] == ["one"]
    assert relay.result == "done"

    async def broken() -> None:
        raise ValueError("failed")

    with pytest.raises(ValueError, match="failed"):
        _ = [event async for event in NestedEvents().run(broken())]
