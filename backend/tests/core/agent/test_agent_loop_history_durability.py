"""The model's history survives a run that does not finish.

The regression: two stopped runs did 26 and 40 tool calls and each saved
a single message. ``research_events`` kept all 69 and 89 entries, so the
operator's transcript showed every step, while the model's history held
only "Stopped by you." A follow-up of "try again" was answered with
"what would you like me to try again?" -- the agent had no memory of
work the operator had just watched it do.

The cause was that ``self.full_messages`` was assigned only at terminal
yields, so a run interrupted between them published nothing. Codex
records each item as it completes and never accumulates a history it can
lose; these pin the equivalent property here.
"""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.core.agent.loop.compaction_pass import IterationCompaction
from backend.core.agent.loop.responses_session import ResponsesHostCompactionRequired
from backend.core.ops.usage_introspection import UsageDetails
from backend.tests.core.agent.agent_loop_regression_helpers import *  # noqa: F403


def _loop(tool, streams):
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
    )
    loop._client = FakeClient(streams)  # type: ignore[attr-defined]
    return loop


class _CompactionRecoverySession:
    manages_context = True

    def __init__(self) -> None:
        self.calls = 0
        self.reset_calls = 0

    async def create_stream(self, **_kwargs):
        self.calls += 1
        if self.calls == 1:
            raise ResponsesHostCompactionRequired("native compaction failed")
        return FakeStream([_chunk(text="Done.")])

    async def reset_context(self) -> None:
        self.reset_calls += 1

    async def close(self) -> None:
        return None

    def checkpoint_state(self):
        return None


@pytest.mark.asyncio
async def test_native_compaction_failure_forces_host_compaction_and_retries(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _CompactionRecoverySession()
    forced: list[bool] = []

    async def fake_compaction(messages, **kwargs):
        forced.append(bool(kwargs.get("force")))
        compacted = [messages[0], {"role": "user", "content": "compacted state"}]
        return IterationCompaction(
            messages=compacted,
            was_compacted=True,
            usage=UsageDetails(prompt_tokens=100, completion_tokens=20),
            before_tokens=250_000,
            after_tokens=2_000,
        )

    monkeypatch.setattr(
        "backend.core.agent.loop.runner.create_model_session",
        lambda **_kwargs: session,
    )
    monkeypatch.setattr(
        "backend.core.agent.loop.compaction_pass.run_iteration_compaction",
        fake_compaction,
    )
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[],
        system_prompt="Agent test prompt",
        client_type="responses_websocket",
    )
    loop._client = FakeClient([])  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "go"}])]

    assert forced == [True]
    assert session.calls == 2
    assert session.reset_calls == 1
    assert final_text_from_events(events) == "Done."
    compact = next(event for event in events if event.type == "compact")
    assert compact.data == {
        "message": "Context compacted after provider fallback",
        "before_tokens": 250_000,
        "after_tokens": 2_000,
    }
    assert loop.total_input_tokens == 100
    assert loop.total_output_tokens == 20


@pytest.mark.asyncio
async def test_failed_host_compaction_stops_without_resending_oversized_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    session = _CompactionRecoverySession()

    async def failed_compaction(messages, **_kwargs):
        return IterationCompaction(
            messages=messages,
            was_compacted=False,
            usage=UsageDetails(),
            before_tokens=250_000,
            after_tokens=250_000,
        )

    monkeypatch.setattr(
        "backend.core.agent.loop.runner.create_model_session",
        lambda **_kwargs: session,
    )
    monkeypatch.setattr(
        "backend.core.agent.loop.compaction_pass.run_iteration_compaction",
        failed_compaction,
    )
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[],
        system_prompt="Agent test prompt",
        client_type="responses_websocket",
    )
    loop._client = FakeClient([])  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "go"}])]

    assert session.calls == 1
    assert session.reset_calls == 0
    error = next(event for event in events if event.type == "error")
    assert error.data["message"].startswith("Context compaction failed")
    assert not any(event.type == "text_final" for event in events)


@pytest.mark.asyncio
async def test_history_is_visible_before_the_run_finishes() -> None:
    """A consumer that stops reading mid-run still sees the work.

    This is the actual stop path: the SSE consumer breaks out of the
    generator, so nothing after the break in the loop body runs.
    """
    tool = RecordingTool()
    streams = [
        [_chunk(tool_call=_tool_call("call-1", "record_qda_step", '{"step": 1}'))],
        [_chunk(tool_call=_tool_call("call-2", "record_qda_step", '{"step": 2}'))],
        [_chunk(text="Done.")],
    ]
    loop = _loop(tool, streams)

    seen_at_first_result: list[dict] = []
    async for event in loop.run([{"role": "user", "content": "go"}]):
        if event.type == "tool_result":
            # Snapshot the published history exactly as a stopping
            # consumer would find it, then abandon the run.
            seen_at_first_result = list(loop.full_messages)
            break

    assert tool.calls == [{"step": 1}]
    # The system prompt, the user turn, the assistant tool call, and the
    # tool result are all present -- not an empty list.
    roles = [m.get("role") for m in seen_at_first_result]
    assert roles[0] == "system"
    assert "user" in roles
    assert "tool" in roles, f"tool result missing from published history: {roles}"


@pytest.mark.asyncio
async def test_history_is_published_before_the_first_event() -> None:
    """Stop can arrive while the first provider request is still starting."""
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[RecordingTool()],
        system_prompt="Agent test prompt",
        agent_goal_state={
            "id": "goal-1",
            "objective": "Finish the roster",
            "status": "active",
        },
    )
    loop._client = FakeClient([])  # type: ignore[attr-defined]
    replay = [{"role": "user", "content": "Persist all 110 sources"}]

    async for event in loop.run(replay):
        assert event.type == "goal_update"
        break

    assert replay[0] in loop.full_messages


@pytest.mark.asyncio
async def test_published_history_is_the_live_list_not_a_snapshot() -> None:
    tool = RecordingTool()
    loop = _loop(
        tool,
        [
            [_chunk(tool_call=_tool_call("call-1", "record_qda_step", '{"step": 1}'))],
            [_chunk(text="Done.")],
        ],
    )
    lengths: list[int] = []
    async for event in loop.run([{"role": "user", "content": "go"}]):
        if event.type in {"tool_start", "tool_result"}:
            lengths.append(len(loop.full_messages))

    # Grows as the run proceeds rather than appearing all at once at the end.
    assert lengths == sorted(lengths)
    assert lengths and lengths[-1] > 1


@pytest.mark.asyncio
async def test_completed_run_still_publishes_its_history() -> None:
    tool = RecordingTool()
    loop = _loop(
        tool,
        [
            [_chunk(tool_call=_tool_call("call-1", "record_qda_step", '{"step": 1}'))],
            [_chunk(text="All done.")],
        ],
    )
    events = [event async for event in loop.run([{"role": "user", "content": "go"}])]

    assert final_text_from_events(events) == "All done."
    roles = [m.get("role") for m in loop.full_messages]
    assert roles.count("system") == 1
    assert "tool" in roles


@pytest.mark.asyncio
async def test_model_tool_history_exposes_runtime_tool_call_id() -> None:
    tool = RecordingTool()
    loop = _loop(
        tool,
        [
            [_chunk(tool_call=_tool_call("call-real-123", "record_qda_step", '{"step": 1}'))],
            [_chunk(text="Done.")],
        ],
    )

    _events = [event async for event in loop.run([{"role": "user", "content": "go"}])]

    tool_message = next(message for message in loop.full_messages if message["role"] == "tool")
    payload = json.loads(tool_message["content"])
    assert payload["_agent_runtime"] == {
        "tool_name": "record_qda_step",
        "tool_call_id": "call-real-123",
    }


@pytest.mark.asyncio
async def test_history_survives_compaction_reassignment() -> None:
    """maybe_compact returns a new list; the alias must be restored or a
    stop just after compaction would publish nothing again."""
    tool = RecordingTool()
    loop = _loop(
        tool,
        [
            [_chunk(tool_call=_tool_call("call-1", "record_qda_step", '{"step": 1}'))],
            [_chunk(text="Done.")],
        ],
    )

    async def fake_compact(messages, *args, **kwargs):
        # Returns a *different* list object, as the real one does.
        return list(messages), True, UsageDetails(prompt_tokens=10, completion_tokens=5)

    import backend.core.agent.loop.compaction_pass as compaction_mod

    original = compaction_mod.maybe_compact
    compaction_mod.maybe_compact = fake_compact
    try:
        async for event in loop.run([{"role": "user", "content": "go"}]):
            if event.type == "tool_result":
                mid_run = list(loop.full_messages)
                break
    finally:
        compaction_mod.maybe_compact = original

    assert [m.get("role") for m in mid_run].count("system") == 1
    assert "tool" in [m.get("role") for m in mid_run]


@pytest.mark.asyncio
async def test_compaction_does_not_inject_host_plan_context() -> None:
    tool = RecordingTool()
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
        agent_goal_state={
            "id": "goal-1",
            "objective": "Process every document",
            "status": "active",
            "tokens_used": 10,
            "continuation_count": 3,
            "plan_state": {
                "plan": [{"step": "Process documents", "status": "in_progress"}],
            },
        },
    )
    loop._client = FakeClient([])  # type: ignore[attr-defined]

    async def fake_compact(messages, *args, **kwargs):
        return list(messages), True, UsageDetails(prompt_tokens=10, completion_tokens=5)

    import backend.core.agent.loop.compaction_pass as compaction_mod

    original = compaction_mod.maybe_compact
    compaction_mod.maybe_compact = fake_compact
    try:
        async for event in loop.run([{"role": "user", "content": "continue"}]):
            if event.type == "compact":
                break
    finally:
        compaction_mod.maybe_compact = original

    plan_messages = [
        str(message.get("content") or "")
        for message in loop.full_messages
        if "<current_plan>" in str(message.get("content") or "")
    ]
    assert plan_messages == []


# --- a stopped run leaves a valid history, not just a durable one -------


def test_unanswered_tool_calls_are_closed() -> None:
    """Stopping mid tool-batch used to store tool_calls with no results.

    Providers reject that with "No tool output found for function call",
    so making history durable without making it valid traded amnesia for
    a hard 400.
    """
    from backend.core.agent.loop.messages import close_unanswered_tool_calls

    torn = [
        {"role": "user", "content": "go"},
        {
            "role": "assistant",
            "tool_calls": [
                {"id": "call-1", "function": {"name": "t", "arguments": "{}"}},
                {"id": "call-2", "function": {"name": "t", "arguments": "{}"}},
            ],
        },
        {"role": "tool", "tool_call_id": "call-1", "content": "{}"},
    ]
    repaired = close_unanswered_tool_calls(torn)

    answered = {m["tool_call_id"] for m in repaired if m.get("role") == "tool"}
    assert answered == {"call-1", "call-2"}
    synthetic = next(m for m in repaired if m.get("tool_call_id") == "call-2")
    # The model is told the call was cut off, not left to infer a hole.
    assert "interrupted" in synthetic["content"]


def test_complete_history_is_untouched() -> None:
    from backend.core.agent.loop.messages import close_unanswered_tool_calls

    intact = [
        {"role": "user", "content": "go"},
        {
            "role": "assistant",
            "tool_calls": [{"id": "call-1", "function": {"name": "t", "arguments": "{}"}}],
        },
        {"role": "tool", "tool_call_id": "call-1", "content": "{}"},
    ]
    assert close_unanswered_tool_calls(intact) == intact


def test_repair_preserves_message_order() -> None:
    from backend.core.agent.loop.messages import close_unanswered_tool_calls

    repaired = close_unanswered_tool_calls(
        [
            {
                "role": "assistant",
                "tool_calls": [{"id": "c1", "function": {"name": "t", "arguments": "{}"}}],
            },
            {"role": "user", "content": "keep going"},
        ]
    )
    # The synthesised result sits with its call, before the next turn.
    assert [m.get("role") for m in repaired] == ["assistant", "tool", "user"]
