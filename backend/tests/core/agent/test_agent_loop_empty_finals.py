"""Empty model completions must end a turn loudly, never silently.

Seen with both the ChatGPT Codex and Gemini providers: after real tool work the model returned a
fully empty completion; every nudge budget was exhausted and the loop yielded a bare ``done``,
so the operator saw a blank bubble and the stream layer's generic
"finished without returning a response" banner with no cause. Separately,
the workflow-status blanker emptied legitimate finals after successful
workflow generation, tripping the same banner on turns that had actually
succeeded.
"""

from __future__ import annotations

import pytest

from backend.core.agent.loop import AgentLoop
from backend.core.agent.loop.error_messages import EMPTY_AFTER_TOOLS_DETAIL
from backend.tests.core.agent.agent_loop_regression_helpers import (
    FakeClient,
    RecordingTool,
    _chunk,
    _tool_call,
)


def _make_loop(tools, streams) -> AgentLoop:
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=tools,
        system_prompt="Agent test prompt",
    )
    loop._client = FakeClient(streams)  # type: ignore[attr-defined]
    return loop


@pytest.mark.asyncio
async def test_empty_completion_after_tools_surfaces_error() -> None:
    tool = RecordingTool()
    streams = [
        [_chunk(tool_call=_tool_call("call-1", "record_qda_step", '{"note": "step"}'))],
        # The model then returns nothing at all — no text, no tool calls —
        # for the final turn and every nudge retry.
        [],
        [],
        [],
        [],
    ]
    loop = _make_loop([tool], streams)

    events = [event async for event in loop.run([{"role": "user", "content": "go"}])]

    types = [event.type for event in events]
    assert "done" in types
    error_events = [e for e in events if e.type == "error"]
    assert error_events, "an exhausted empty completion must surface an error"
    assert "empty response" in error_events[-1].data["message"]
    assert error_events[-1].data["detail"] == EMPTY_AFTER_TOOLS_DETAIL
    assert "rate-limit" not in EMPTY_AFTER_TOOLS_DETAIL.casefold()


@pytest.mark.asyncio
async def test_empty_completion_without_tools_stays_silent() -> None:
    # A trivial conversational turn where the model says nothing: no tool
    # work was lost, so no error event — the stream layer's banner covers it.
    streams = [[], [], [], []]
    loop = _make_loop([], streams)

    events = [event async for event in loop.run([{"role": "user", "content": "hi"}])]

    assert [e.type for e in events if e.type == "error"] == []
    assert events[-1].type == "done"
