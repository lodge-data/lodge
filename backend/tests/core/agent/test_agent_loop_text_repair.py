"""Regression coverage for agent-loop execution behavior."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.core.agent.agent_loop_regression_helpers import *  # noqa: F403

from backend.core.agent.verification import VerificationVerdict


@pytest.mark.asyncio
async def test_goal_context_user_input_and_tools_share_the_first_request() -> None:
    tool = RecordingTool(name="inspect_work")
    fake_client = FakeClient([[_chunk(text="Working on it.")]])
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Stable Codex-derived instructions.",
        agent_goal_state={
            "id": "00000000-0000-4000-8000-000000000001",
            "objective": "Verify every source",
            "status": "active",
        },
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    _ = [event async for event in loop.run([{"role": "user", "content": "continue"}])]

    first_request = fake_client.completions.messages_seen[0]
    assert [message["role"] for message in first_request] == ["system", "user", "user"]
    assert first_request[0]["content"] == "Stable Codex-derived instructions."
    assert "Continue working toward the active thread goal." in first_request[1]["content"]
    assert first_request[2]["content"] == "continue"
    assert fake_client.completions.tools_seen[0][0]["function"]["name"] == "inspect_work"


@pytest.mark.asyncio
async def test_active_goal_assistant_message_ends_turn_for_idle_handoff() -> None:
    update_goal = InMemoryUpdateGoalTool()
    fake_client = FakeClient(
        [
            [_chunk(text="I verified the first six sources; the rest remain.")],
            [
                _chunk(
                    tool_call=_tool_call(
                        "call-complete",
                        "update_goal",
                        '{"status":"complete"}',
                    )
                )
            ],
            [_chunk(text="All sources are now verified.")],
        ]
    )
    goal_id = "00000000-0000-4000-8000-000000000001"
    resolutions: list[bool] = []

    def resolve_completion(goal_id: str, accept: bool, final_text: str) -> dict:
        del final_text
        resolutions.append(accept)
        return {
            "id": goal_id,
            "objective": "Build every requested record",
            "status": "complete" if accept else "active",
        }

    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[update_goal],
        system_prompt="Agent test prompt",
        agent_goal_state={
            "id": goal_id,
            "objective": "Build every requested record",
            "status": "active",
        },
        goal_completion_recorder=resolve_completion,
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    async def accepting_verifier(objective: str, claim: str) -> VerificationVerdict:
        return VerificationVerdict(verdict="complete", explanation="verified")

    loop._verify_completion = accepting_verifier  # type: ignore[assignment]

    events = [event async for event in loop.run([{"role": "user", "content": "continue"}])]

    assert len(fake_client.completions.messages_seen) == 1
    assert update_goal.statuses == []
    assert resolutions == []
    assert final_text_from_events(events) == "I verified the first six sources; the rest remain."
    assert events[-1].type == "done"


class RenderPreviewTool(Tool):
    def name(self) -> str:
        return "run_python"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": "Returns rendered document previews.",
            "parameters": {"type": "object", "properties": {"action": {"type": "string"}}},
        }

    async def execute(self, tool_input: dict) -> Any:
        return {
            "ok": True,
            "render_hint": "deliverable_verify",
            "message": "Rendered document.",
            "_vision_images": ["data:image/png;base64,aGVsbG8="],
            "_vision_caption": "Rendered page.",
        }

    def is_read_only(self) -> bool:
        # Test double: no durable effect, so it is not gated.
        return True


@pytest.mark.asyncio
async def test_agent_loop_warns_when_render_images_cannot_reach_model() -> None:
    streams = [
        [_chunk(tool_call=_tool_call("call-1", "run_python", '{"action": "verify_document"}'))],
        [_chunk(text="Done: visual verification is unavailable in this run.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[RenderPreviewTool()],
        system_prompt="Agent test prompt",
        supports_vision=False,
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "check it"}])]
    tool_result = next(event for event in events if event.type == "tool_result")

    assert tool_result.data["result"]["visual_verification_unavailable"] is True
    assert (
        "has not visually inspected"
        in tool_result.data["result"]["visual_verification_unavailable_reason"]
    )
    assert not any(
        isinstance(message.get("content"), list)
        for seen in fake_client.completions.messages_seen
        for message in seen
    )
    assert any(
        message.get("role") == "tool"
        and "You have NOT visually inspected those images" in str(message.get("content"))
        for message in fake_client.completions.messages_seen[-1]
    )


@pytest.mark.asyncio
async def test_agent_loop_passes_render_images_to_chatgpt_codex_when_vision_enabled() -> None:
    streams = [
        [_chunk(tool_call=_tool_call("call-1", "run_python", '{"action": "verify_document"}'))],
        [_chunk(text="Done: inspected the render.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="",
        model="test-model",
        tools=[RenderPreviewTool()],
        system_prompt="Agent test prompt",
        provider="chatgpt_codex",
        supports_vision=True,
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "check it"}])]
    tool_result = next(event for event in events if event.type == "tool_result")
    sent = fake_client.completions.messages_seen[-1]
    multimodal_messages = [message for message in sent if isinstance(message.get("content"), list)]

    assert "visual_verification_unavailable" not in tool_result.data["result"]
    assert multimodal_messages
    assert multimodal_messages[-1]["content"][0]["text"].startswith("Lodge sent this")
    assert not any("images" in message for message in sent)
    assert loop.full_messages[-2]["images"] == ["data:image/png;base64,aGVsbG8="]
    assert any(
        part.get("type") == "image_url"
        for message in multimodal_messages
        for part in message["content"]
        if isinstance(part, dict)
    )


@pytest.mark.asyncio
async def test_agent_loop_allows_short_plain_text_without_tool_history() -> None:
    streams = [[_chunk(text="Hi!")]]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "hello"}])]
    text = final_text_from_events(events)

    assert text == "Hi!"
    assert len(fake_client.completions.messages_seen) == 1


@pytest.mark.asyncio
async def test_agent_loop_allows_short_text_after_plain_think_tags() -> None:
    streams = [[_chunk(text="<think>greeting</think> Hi!")]]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "hello"}])]
    text = final_text_from_events(events)

    assert text == "Hi!"
    assert len(fake_client.completions.messages_seen) == 1


@pytest.mark.asyncio
async def test_agent_loop_no_longer_nudges_on_incomplete_sounding_prose() -> None:
    """Stopping mid-task is no longer inferred from wording.

    This used to fire off a phrase list ("remain uncoded", "the next step
    is"), which is the same mechanism that let a false completion through
    on a durable goal: it only catches a model that happens to confess in
    words somebody already wrote down. Goal runs are now settled by an
    independent verifier reading the artifacts. Non-goal runs simply end,
    and the operator can say continue -- which is honest, rather than a
    nudge that fires on some phrasings and not others.
    """
    tool = RecordingTool()
    streams = [
        [
            _chunk(
                tool_call=_tool_call(
                    "call-1",
                    "record_qda_step",
                    '{"step": 1}',
                )
            )
        ],
        [
            _chunk(
                text=(
                    "Done: I checked the workspace and 30 documents remain "
                    "uncoded. The next step is to code those documents."
                )
            )
        ],
        [
            _chunk(
                tool_call=_tool_call(
                    "call-2",
                    "record_qda_step",
                    '{"step": 2}',
                )
            )
        ],
        [_chunk(text="Done: the workspace pass is complete.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [
        event
        async for event in loop.run([{"role": "user", "content": "go ahead and code all of them"}])
    ]
    text = final_text_from_events(events)

    # The turn ends on the model's own answer; no phrase-triggered nudge.
    assert [call["step"] for call in tool.calls] == [1]
    assert "30 documents remain uncoded" in text
    assert not any(
        message["role"] == "user"
        and "requested workspace task is not complete" in message["content"]
        for message in loop.full_messages
    )


@pytest.mark.asyncio
async def test_agent_loop_leaves_active_goal_for_successor_run() -> None:
    tool = RecordingTool(name="record_qda_step")
    update_goal = InMemoryUpdateGoalTool()
    streams = [
        [_chunk(text="Done: I coded a batch and can continue.")],
        [
            _chunk(
                tool_call=_tool_call(
                    "call-1",
                    "record_qda_step",
                    '{"step": 1}',
                )
            )
        ],
        [
            _chunk(
                tool_call=_tool_call(
                    "call-2",
                    "update_goal",
                    '{"status": "complete", "reason": "workspace status shows no uncoded docs"}',
                )
            )
        ],
        [_chunk(text="Done: the workspace is fully coded.")],
    ]
    fake_client = FakeClient(streams)
    completion_resolutions: list[bool] = []

    def resolve_completion(goal_id: str, accept: bool, final_text: str) -> dict:
        del final_text
        completion_resolutions.append(accept)
        return {
            "id": goal_id,
            "objective": "test",
            "status": "complete" if accept else "active",
        }

    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool, update_goal],
        system_prompt="Agent test prompt",
        agent_goal_state={
            "objective": "Verify every step in the workflow automation",
            "status": "active",
        },
        goal_completion_recorder=resolve_completion,
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    async def accepting_verifier(objective: str, claim: str) -> VerificationVerdict:
        # This test is about the terminal update_goal call, not about
        # verification; a verifier that accepts keeps it focused.
        return VerificationVerdict(verdict="complete", explanation="verified")

    loop._verify_completion = accepting_verifier  # type: ignore[assignment]

    events = [event async for event in loop.run([{"role": "user", "content": "continue"}])]
    text = final_text_from_events(events)

    assert text == "Done: I coded a batch and can continue."
    assert tool.calls == []
    assert update_goal.statuses == []
    assert completion_resolutions == []
    assert any(
        event.type == "goal_update" and event.data.get("goal", {}).get("status") == "active"
        for event in events
    )
    assert any(
        message["role"] == "user" and "This goal persists across turns" in message["content"]
        for message in loop.full_messages
    )
    assert len(fake_client.completions.messages_seen) == 1


async def test_agent_loop_refuses_tool_call_that_crosses_goal_budget() -> None:
    tool = RecordingTool()
    usage = SimpleNamespace(
        prompt_tokens=8,
        completion_tokens=4,
        prompt_tokens_details=None,
    )
    streams = [
        [
            _chunk(
                tool_call=_tool_call(
                    "call-1",
                    "record_qda_step",
                    '{"step": 1}',
                )
            ),
            SimpleNamespace(usage=usage, choices=[]),
        ],
        [_chunk(text="The goal reached its token budget before the write executed.")],
    ]
    fake_client = FakeClient(streams)

    def record_usage(tokens: int, elapsed: int) -> dict:
        del elapsed
        return {
            "objective": "Bounded task",
            "status": "budget_limited",
            "tokens_used": tokens,
        }

    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
        agent_goal_state={"objective": "Bounded task", "status": "active"},
        goal_usage_recorder=record_usage,
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "run"}])]

    assert tool.calls == []
    result = next(event for event in events if event.type == "tool_result")
    assert result.data["result"]["error_kind"] == "goal_budget_limited"
    assert final_text_from_events(events) == (
        "The goal reached its token budget before the write executed."
    )


@pytest.mark.asyncio
async def test_agent_loop_emits_plan_update_event() -> None:
    update_plan = InMemoryUpdatePlanTool()
    streams = [
        [
            _chunk(
                tool_call=_tool_call(
                    "call-1",
                    "update_plan",
                    '{"plan": [{"step": "List uncoded documents", "status": "in_progress"}]}',
                )
            )
        ],
        [_chunk(text="Done.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[update_plan],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "plan it"}])]

    plan_events = [event for event in events if event.type == "plan_update"]
    assert len(plan_events) == 1
    assert plan_events[0].data["plan"][0]["step"] == "List uncoded documents"


@pytest.mark.asyncio
async def test_agent_loop_keeps_tool_turn_narration_out_of_final_text() -> None:
    """Narration attached to a tool-call turn streams live as deltas but
    is closed by ``tool_start`` and never folded into ``text_final``."""
    tool = RecordingTool()
    streams = [
        [
            _chunk(
                text="now active and will automatically run",
                tool_call=_tool_call(
                    "call-1",
                    "record_qda_step",
                    '{"step": 1}',
                ),
            )
        ],
        [_chunk(text="Done.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "Run it"}])]
    text = final_text_from_events(events)
    event_types = [event.type for event in events]
    narration = "".join(
        event.data["text"]
        for event in events[: event_types.index("tool_start")]
        if event.type == "text_delta"
    )

    assert text == "Done."
    assert "now active" not in text
    assert narration == "now active and will automatically run"


@pytest.mark.asyncio
async def test_agent_loop_emits_empty_text_final_to_clear_stale_deltas() -> None:
    """An ordinary assistant message still ends its turn normally."""
    streams = [[_chunk(text="Done: I coded the requested batch.")]]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "continue"}])]
    final_events = [event for event in events if event.type == "text_final"]

    assert delta_text_from_events(events) == "Done: I coded the requested batch."
    assert len(final_events) == 1
    assert final_events[0].data["text"] == "Done: I coded the requested batch."
    assert events[-1].type == "done"
    assert len(fake_client.completions.messages_seen) == 1


@pytest.mark.asyncio
async def test_agent_loop_preserves_provider_tool_call_extra_content() -> None:
    tool = RecordingTool()
    extra_content = {"google": {"thought_signature": "signature-a"}}
    streams = [
        [
            _chunk(
                tool_call=_tool_call(
                    "call-1",
                    "record_qda_step",
                    '{"step": 1}',
                    extra_content=extra_content,
                ),
            )
        ],
        [_chunk(text="Done.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "Run it"}])]
    text = final_text_from_events(events)
    second_request_messages = fake_client.completions.messages_seen[1]
    assistant_tool_message = next(
        message
        for message in second_request_messages
        if message.get("role") == "assistant" and message.get("tool_calls")
    )

    assert text == "Done."
    assert assistant_tool_message["tool_calls"][0]["extra_content"] == extra_content


@pytest.mark.asyncio
async def test_agent_loop_preserves_nested_provider_tool_call_extra_content() -> None:
    tool = RecordingTool()
    extra_content = {"google": {"thought_signature": "signature-from-function"}}
    streams = [
        [
            _chunk(
                tool_call=_tool_call(
                    "call-1",
                    "record_qda_step",
                    '{"step": 1}',
                    function_extra_content=extra_content,
                ),
            )
        ],
        [_chunk(text="Done.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "Run it"}])]
    second_request_messages = fake_client.completions.messages_seen[1]
    assistant_tool_message = next(
        message
        for message in second_request_messages
        if message.get("role") == "assistant" and message.get("tool_calls")
    )

    assert final_text_from_events(events) == "Done."
    assert assistant_tool_message["tool_calls"][0]["extra_content"] == extra_content


@pytest.mark.asyncio
async def test_agent_loop_sanitizes_unsigned_tool_history_for_gemini() -> None:
    streams = [[_chunk(text="Done.")]]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="gemini-2.5-pro",
        tools=[],
        system_prompt="Agent test prompt",
        provider="google",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [
        event
        async for event in loop.run(
            [
                {"role": "user", "content": "Build the automation"},
                {
                    "role": "assistant",
                    "content": None,
                    "tool_calls": [
                        {
                            "id": "call-1",
                            "type": "function",
                            "function": {
                                "name": "control_workflow_automation",
                                "arguments": '{"action": "start_test_run"}',
                            },
                        }
                    ],
                },
                {
                    "role": "tool",
                    "tool_call_id": "call-1",
                    "content": '{"ok": true}',
                },
                {"role": "user", "content": "continue"},
            ]
        )
    ]
    request_messages = fake_client.completions.messages_seen[0]

    assert final_text_from_events(events) == "Done."
    assert not any(message.get("tool_calls") for message in request_messages)
    assert not any(message.get("role") == "tool" for message in request_messages)
    assert any(
        message.get("role") == "user"
        and "Prior Lodge tool-call history was converted to text" in message.get("content", "")
        and "control_workflow_automation" in message.get("content", "")
        and '{"ok": true}' in message.get("content", "")
        for message in request_messages
    )


@pytest.mark.asyncio
async def test_agent_loop_keeps_signed_tool_history_for_gemini() -> None:
    tool = RecordingTool()
    extra_content = {"google": {"thought_signature": "signature-a"}}
    streams = [
        [
            _chunk(
                tool_call=_tool_call(
                    "call-1",
                    "record_qda_step",
                    '{"step": 1}',
                    extra_content=extra_content,
                ),
            )
        ],
        [_chunk(text="Done.")],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="gemini-2.5-pro",
        tools=[tool],
        system_prompt="Agent test prompt",
        provider="google",
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "Run it"}])]
    second_request_messages = fake_client.completions.messages_seen[1]
    assistant_tool_message = next(
        message
        for message in second_request_messages
        if message.get("role") == "assistant" and message.get("tool_calls")
    )

    assert final_text_from_events(events) == "Done."
    assert assistant_tool_message["tool_calls"][0]["extra_content"] == extra_content


@pytest.mark.asyncio
async def test_agent_loop_honors_max_iterations_override() -> None:
    from backend.core.agent.loop.helpers import MAX_ITERATIONS

    tool = RecordingTool()
    streams = [
        [_chunk(tool_call=_tool_call("call-1", "record_qda_step", '{"step": 1}'))],
        [_chunk(tool_call=_tool_call("call-2", "record_qda_step", '{"step": 2}'))],
        [_chunk(tool_call=_tool_call("call-3", "record_qda_step", '{"step": 3}'))],
    ]
    fake_client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
        max_iterations=2,
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "Run it"}])]

    errors = [event for event in events if event.type == "error"]
    assert errors, "expected a max-iterations error event"
    assert "maximum iterations (2)" in errors[0].data["message"]
    assert errors[0].data["terminal_goal_status"] == "blocked"
    assert len(fake_client.completions.messages_seen) == 2
    assert len(tool.calls) == 2
    # The default cap stays in force when no override is given, and a
    # non-positive override never disables the bound.
    default_loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[],
        system_prompt="Agent test prompt",
    )
    assert default_loop._max_iterations == MAX_ITERATIONS  # type: ignore[attr-defined]
    zero_loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[],
        system_prompt="Agent test prompt",
        max_iterations=0,
    )
    assert zero_loop._max_iterations == MAX_ITERATIONS  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_active_goal_keeps_running_until_the_model_finishes() -> None:
    tool = RecordingTool()
    fake_client = FakeClient(
        [
            [_chunk(tool_call=_tool_call("call-1", "record_qda_step", '{"step": 1}'))],
            [_chunk(tool_call=_tool_call("call-2", "record_qda_step", '{"step": 2}'))],
            [_chunk(text="Done.")],
        ]
    )
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
        agent_goal_state={
            "id": "00000000-0000-4000-8000-000000000001",
            "objective": "Complete every governed record",
            "status": "active",
        },
    )
    loop._client = fake_client  # type: ignore[attr-defined]

    events = [event async for event in loop.run([{"role": "user", "content": "Run it"}])]

    assert tool.calls == [{"step": 1}, {"step": 2}]
    assert len(fake_client.completions.messages_seen) == 3
    assert final_text_from_events(events) == "Done."
    assert not any(event.data.get("checkpointed") for event in events if event.type == "done")
