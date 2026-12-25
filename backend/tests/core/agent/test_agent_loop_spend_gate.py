"""The agent loop's per-iteration spend gate.

Covers the gate block in ``backend/core/agent/loop/runner.py`` — named
here so the mutation gate's rg-based selection finds this file when that
module changes, rather than three unrelated modules that merely contain
the word "runner" and never import the agent loop at all.

The entry check in ``dispatch`` runs once, before the run starts. A long
run resolves its credentials once and then spends for hours, so the loop
re-asks each iteration. These tests pin that the gate is consulted every
turn, that a breach ends the run as a readable terminal event rather than
an exception, and that the work completed before the breach survives.
"""

from __future__ import annotations

import pytest

from backend.core.agent.loop import AgentLoop
from backend.core.ops.spend_gate import SpendLimitExceededError, SpendRefusal
from backend.tests.core.agent.agent_loop_regression_helpers import (
    FakeClient,
    RecordingTool,
    _chunk,
    _tool_call,
)


def _refusal() -> SpendLimitExceededError:
    return SpendLimitExceededError(
        SpendRefusal(
            scope="tenant_budget",
            detail="Monthly tenant LLM budget exhausted: $12.00 of $10.00 used.",
            used_usd=12.0,
            limit_usd=10.0,
        )
    )


def _make_loop(tools, streams, spend_gate) -> AgentLoop:
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=tools,
        system_prompt="Agent test prompt",
        spend_gate=spend_gate,
    )
    loop._client = FakeClient(streams)  # type: ignore[attr-defined]
    return loop


@pytest.mark.asyncio
async def test_gate_passing_does_not_disturb_a_normal_run() -> None:
    calls: list[int] = []

    def _gate() -> None:
        calls.append(1)

    loop = _make_loop([], [[_chunk(text="All done.")]], _gate)

    events = [event async for event in loop.run([{"role": "user", "content": "go"}])]

    assert calls, "the gate must be consulted at least once"
    assert "error" not in [event.type for event in events]


@pytest.mark.asyncio
async def test_breach_before_the_first_turn_stops_the_run_without_spending() -> None:
    """A tenant already over budget never reaches the model."""

    def _gate() -> None:
        raise _refusal()

    # A stream is supplied but must go unconsumed: the gate precedes the call.
    loop = _make_loop([], [[_chunk(text="should never be produced")]], _gate)

    events = [event async for event in loop.run([{"role": "user", "content": "go"}])]

    assert [event.type for event in events] == ["error"]
    error = events[0]
    assert error.data["code"] == "spend_limit_exceeded"
    # Not "blocked": a spend stop is resumable once the budget is raised
    # or the period rolls over, and the goal audit distinguishes the two.
    assert error.data["terminal_goal_status"] == "usage_limited"
    assert error.data["refusal"]["scope"] == "tenant_budget"
    # The stream carries no spend figures: this event goes to whichever
    # tenant member sent the message, and the amounts are admin-gated.
    assert "limit_usd" not in error.data["refusal"]
    assert "used_usd" not in error.data["refusal"]
    assert "12.00" not in str(error.data)
    assert "10.00" not in str(error.data)
    assert "text_delta" not in [event.type for event in events]


@pytest.mark.asyncio
async def test_breach_mid_run_ends_the_run_and_keeps_completed_work() -> None:
    """The runaway case the entry check cannot catch.

    The first turn spends normally; the budget is crossed while it runs;
    the second iteration is refused. The messages accumulated so far must
    still be on the loop, because the caller persists them after run()
    returns and that work really happened.
    """
    tool = RecordingTool()
    allowed = [True]

    def _gate() -> None:
        if allowed[0]:
            allowed[0] = False
            return
        raise _refusal()

    streams = [
        [_chunk(tool_call=_tool_call("call-1", tool.name(), '{"step": 1}'))],
        [_chunk(text="This second turn must never be reached.")],
    ]
    loop = _make_loop([tool], streams, _gate)

    events = [event async for event in loop.run([{"role": "user", "content": "go"}])]

    types = [event.type for event in events]
    assert types[-1] == "error"
    assert events[-1].data["code"] == "spend_limit_exceeded"
    # The first turn's tool really ran, and its transcript is preserved for
    # the caller to persist.
    assert tool.calls, "the pre-breach turn should have executed"
    assert loop.full_messages, "completed work must survive the refusal"


@pytest.mark.asyncio
async def test_loop_without_a_gate_is_unchanged() -> None:
    """Callers that pass no gate (scripts, benchmarks) keep working."""
    loop = _make_loop([], [[_chunk(text="All done.")]], None)

    events = [event async for event in loop.run([{"role": "user", "content": "go"}])]

    assert "error" not in [event.type for event in events]
    assert any(event.type == "text_delta" for event in events)
