"""Loop coverage for duplicate dispatch and normalized tool errors."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.core.agent.agent_loop_regression_helpers import *  # noqa: F403


class AlwaysFailingTool(Tool):
    def __init__(self, error: str) -> None:
        self._error = error
        self.calls: list[dict[str, Any]] = []

    def name(self) -> str:
        return "open_workspace_tab"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": "Always fails.",
            "parameters": {"type": "object", "properties": {}},
        }

    async def execute(self, tool_input: dict) -> Any:
        self.calls.append(tool_input)
        return {"error": self._error}

    def is_read_only(self) -> bool:
        return True


def _make_loop(tools: list[Tool], streams: list) -> tuple[AgentLoop, FakeClient]:
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=tools,
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]
    return loop, fake_client


@pytest.mark.asyncio
async def test_identical_calls_in_one_response_execute_once() -> None:
    tool = RecordingTool()
    first = _tool_call("call-1", "record_qda_step", '{"step": 1}')
    duplicate = _tool_call("call-2", "record_qda_step", '{ "step": 1 }')
    duplicate.index = 1
    streams = [
        [_chunk(tool_call=first), _chunk(tool_call=duplicate)],
        [_chunk(text="Both calls completed.")],
    ]
    loop, fake_client = _make_loop([tool], streams)

    events = [event async for event in loop.run([{"role": "user", "content": "go"}])]

    tool_results = [event for event in events if event.type == "tool_result"]
    tool_messages = [
        message
        for message in fake_client.completions.messages_seen[1]
        if message.get("role") == "tool"
    ]
    assert tool.calls == [{"step": 1}]
    assert len(tool_results) == 2
    assert tool_results[1].data["deduplicated"] is True
    assert [message["tool_call_id"] for message in tool_messages] == ["call-1", "call-2"]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("error", "kind", "retryable"),
    [
        ("upstream request timed out", "infra", True),
        ("segment not found in workspace", "not_found", False),
    ],
)
async def test_tool_errors_are_normalized(
    error: str,
    kind: str,
    retryable: bool,
) -> None:
    tool = AlwaysFailingTool(error)
    streams = [
        [_chunk(tool_call=_tool_call("call-1", tool.name(), "{}"))],
        [_chunk(text="The call failed.")],
    ]
    loop, _ = _make_loop([tool], streams)

    events = [event async for event in loop.run([{"role": "user", "content": "go"}])]

    result = next(event for event in events if event.type == "tool_result").data["result"]
    assert result == {"error": error, "error_kind": kind, "retryable": retryable}
