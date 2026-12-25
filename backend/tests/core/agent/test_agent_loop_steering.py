"""Mid-run steering: enqueued operator messages drain into the live loop."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.core.agent.agent_loop_regression_helpers import *  # noqa: F403

import backend.core.agent.steering as steering

STEER_TEXT = "Actually, only code the first two documents."
FRAMED_STEER = f"[operator steering] {STEER_TEXT}"


@pytest.mark.asyncio
async def test_agent_loop_drains_enqueued_steering_into_next_iteration(
    redis_client,
) -> None:
    """A message enqueued while iteration 1's tool runs is injected as a
    user turn before iteration 2's LLM call, and a ``steering_received``
    event is emitted for the activity feed."""
    conversation_id = uuid.uuid4()
    steering.mark_run_active(conversation_id)

    class MidRunOperatorTool(RecordingTool):
        async def execute(self, tool_input: dict) -> Any:
            # Simulates the operator typing while the tool executes:
            # the enqueue lands after iteration 1's drain, so only
            # iteration 2 can pick it up.
            result = await super().execute(tool_input)
            steering.enqueue_steering_message(conversation_id, STEER_TEXT)
            return result

    tool = MidRunOperatorTool()
    streams = [
        [_chunk(tool_call=_tool_call("call-1", "record_qda_step", '{"step": 1}'))],
        [_chunk(text="Done: narrowed the pass to the first two documents.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
        steering_drain=lambda: steering.drain_steering_texts(conversation_id),
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [
        event async for event in loop.run([{"role": "user", "content": "code all docs"}])
    ]

    steering_events = [event for event in events if event.type == "steering_received"]
    assert [event.data["text"] for event in steering_events] == [STEER_TEXT]
    event_types = [event.type for event in events]
    assert event_types.index("steering_received") > event_types.index("tool_result")

    injected = [
        message
        for message in loop.full_messages
        if message.get("role") == "user" and message.get("content") == FRAMED_STEER
    ]
    assert len(injected) == 1
    # Iteration 1's LLM request predates the steering message ...
    assert not any(
        FRAMED_STEER == message.get("content")
        for message in fake_client.completions.messages_seen[0]
    )
    # ... and iteration 2's request carries it, so the model sees the
    # operator's correction before producing its next turn.
    assert any(
        FRAMED_STEER == message.get("content")
        for message in fake_client.completions.messages_seen[1]
    )
    # The queue is drained: nothing leaks into a later run.
    assert steering.drain_steering_texts(conversation_id) == []
    assert final_text_from_events(events) == (
        "Done: narrowed the pass to the first two documents."
    )


@pytest.mark.asyncio
async def test_agent_loop_emits_no_steering_events_when_queue_empty(
    redis_client,
) -> None:
    conversation_id = uuid.uuid4()
    steering.mark_run_active(conversation_id)
    streams = [[_chunk(text="Hi!")]]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[],
        system_prompt="Agent test prompt",
        steering_drain=lambda: steering.drain_steering_texts(conversation_id),
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "hello"}])]

    assert not [event for event in events if event.type == "steering_received"]
    assert final_text_from_events(events) == "Hi!"


@pytest.mark.asyncio
async def test_agent_loop_survives_steering_drain_failure() -> None:
    """A Redis outage in the drain path must not kill a live run."""

    def failing_drain() -> list[str]:
        raise RuntimeError("redis unavailable")

    streams = [[_chunk(text="Hi!")]]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[],
        system_prompt="Agent test prompt",
        steering_drain=failing_drain,
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "hello"}])]

    assert not [event for event in events if event.type == "error"]
    assert final_text_from_events(events) == "Hi!"
