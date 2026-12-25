"""Live-progress event coverage: the agent loop must announce its silent
phases (thinking, tool-argument drafting) and the SSE layer must heartbeat
through stretches with no agent events, so a working run is always
distinguishable from a dead one."""

from __future__ import annotations

import asyncio

import pytest

from backend.core.agent.events import AgentEvent
from backend.core.agent.loop import AgentLoop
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
async def test_thinking_phase_emitted_before_llm_output() -> None:
    streams = [[_chunk(text="All done.")]]
    loop = _make_loop([], streams)

    events = [event async for event in loop.run([{"role": "user", "content": "go"}])]

    types = [event.type for event in events]
    assert "agent_phase" in types
    first_phase = next(e for e in events if e.type == "agent_phase")
    assert first_phase.data["phase"] == "thinking"
    # The phase marker precedes any visible output.
    assert types.index("agent_phase") < types.index("text_delta")


@pytest.mark.asyncio
async def test_tool_pending_emitted_when_tool_name_streams() -> None:
    tool = RecordingTool()
    streams = [
        [_chunk(tool_call=_tool_call("call-1", tool.name(), '{"step": 1}'))],
        [_chunk(text="Recorded the step.")],
    ]
    loop = _make_loop([tool], streams)

    events = [event async for event in loop.run([{"role": "user", "content": "go"}])]

    types = [event.type for event in events]
    assert "tool_pending" in types
    pending = next(e for e in events if e.type == "tool_pending")
    assert pending.data["tool"] == tool.name()
    # Pending (drafting) strictly precedes execution.
    assert types.index("tool_pending") < types.index("tool_start")


@pytest.mark.asyncio
async def test_heartbeat_fills_silent_stretches_and_cancels_cleanly() -> None:
    from backend.api.research.stream import _with_heartbeat

    async def slow_source():
        yield AgentEvent(type="text_delta", data={"text": "a"})
        await asyncio.sleep(0.08)
        yield AgentEvent(type="done", data={})

    events = [event async for event in _with_heartbeat(slow_source(), interval=0.02)]
    types = [event.type for event in events]
    assert types[0] == "text_delta"
    assert types[-1] == "done"
    assert types.count("heartbeat") >= 1

    # Breaking out mid-stream must not leak the pending read task.
    async def endless_source():
        yield AgentEvent(type="text_delta", data={"text": "a"})
        while True:
            await asyncio.sleep(0.05)
            yield AgentEvent(type="heartbeat_never_reached", data={})

    agen = _with_heartbeat(endless_source(), interval=0.02)
    async for event in agen:
        if event.type == "text_delta":
            break
    await agen.aclose()
    await asyncio.sleep(0.06)  # a leaked task would error/log here


@pytest.mark.asyncio
async def test_stop_never_detaches_a_cancellation_resistant_run() -> None:
    """Stop stays pending until resistant work really exits.

    A truthful "Stopping" state is safer than an untracked task that keeps
    mutating after the UI reports "Stopped" and a new turn is admitted.
    """
    import contextlib

    from backend.api.research.stream import _with_heartbeat

    class StubbornFuture(asyncio.Future):
        """An await that cannot be cancelled: cancel() is refused, so the
        awaiting task only unblocks when the future resolves."""

        def cancel(self, msg=None):  # noqa: ARG002 - signature parity
            return False

    stubborn = StubbornFuture()

    async def wedged_source():
        yield AgentEvent(type="text_delta", data={"text": "before"})
        await stubborn
        yield AgentEvent(type="text_final", data={"text": "after"})

    close_started = asyncio.Event()

    async def consume_and_stop() -> None:
        async with contextlib.aclosing(_with_heartbeat(wedged_source(), interval=0.02)) as events:
            async for event in events:
                if event.type == "heartbeat":
                    close_started.set()
                    break

    consumer = asyncio.create_task(consume_and_stop())
    try:
        await asyncio.wait_for(close_started.wait(), timeout=1)
        await asyncio.sleep(0.05)
        assert consumer.done() is False
        assert not stubborn.done()

        stubborn.set_result(None)
        await asyncio.wait_for(consumer, timeout=1)
    finally:
        if not stubborn.done():
            stubborn.set_result(None)
        await asyncio.gather(consumer, return_exceptions=True)
