"""The permission gate as the loop actually runs it.

The unit tests cover ``resolve``; these cover the wiring, which is where
a permission rail usually fails in practice: prompting for the wrong
thing, applying before the answer arrives, or letting a refusal look like
success to the model.
"""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

from backend.tests.core.agent.agent_loop_regression_helpers import *  # noqa: F403

import asyncio

from backend.core.agent import approvals, permissions
from backend.core.agent.permissions import ToolPreview


class WritingTool(RecordingTool):
    """A mutating tool with a concrete preview."""

    def __init__(self) -> None:
        super().__init__(name="write_records")

    def mutation_kind(self, tool_input: dict) -> str:
        return "ontology_write"

    def preview(self, tool_input: dict) -> ToolPreview:
        return ToolPreview(
            summary=f"Write {tool_input.get('step')} records",
            subject="ontology:write_records",
            details=[("step", str(tool_input.get("step")))],
        )


def _streams():
    return [
        [_chunk(tool_call=_tool_call("call-1", "write_records", '{"step": 1}'))],
        [_chunk(text="Done.")],
    ]


def _loop(tool, mode, conversation_id):
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
        conversation_id=conversation_id,
        permission_mode=mode,
    )
    loop._client = FakeClient(_streams())  # type: ignore[attr-defined]
    return loop


async def _drain(loop, answer=None):
    """Run the loop, optionally answering the first approval prompt."""
    events = []
    async for event in loop.run([{"role": "user", "content": "write them"}]):
        events.append(event)
        if event.type == "approval_request" and answer is not None:
            approvals.resolve(event.data["request_id"], decision=answer)
    return events


@pytest.mark.asyncio
async def test_auto_mode_applies_without_prompting(redis_client) -> None:
    tool = WritingTool()
    events = await _drain(_loop(tool, permissions.PermissionMode.AUTO, uuid.uuid4()))
    assert [e.type for e in events].count("approval_request") == 0
    assert tool.calls == [{"step": 1}]
    assert tool._invocation_context is not None
    assert tool._invocation_context.permission_mode == "auto"


@pytest.mark.asyncio
async def test_approve_mode_prompts_and_applies_on_yes(redis_client) -> None:
    tool = WritingTool()
    conversation_id = uuid.uuid4()
    events = await _drain(
        _loop(tool, permissions.PermissionMode.APPROVE, conversation_id),
        answer=approvals.APPROVE_ONCE,
    )

    prompts = [e for e in events if e.type == "approval_request"]
    assert len(prompts) == 1
    # The prompt carries the concrete change, not just the tool name.
    assert prompts[0].data["preview"]["summary"] == "Write 1 records"
    assert prompts[0].data["tool"] == "write_records"
    assert tool.calls == [{"step": 1}]


@pytest.mark.asyncio
async def test_prompt_is_emitted_before_the_tool_runs(redis_client) -> None:
    """The whole point: nothing is applied while the operator decides."""
    seen_at_prompt: list[list] = []

    tool = WritingTool()

    async def answer_and_snapshot(loop):
        events = []
        async for event in loop.run([{"role": "user", "content": "write them"}]):
            events.append(event)
            if event.type == "approval_request":
                # The tool must not have executed yet.
                seen_at_prompt.append(list(tool.calls))
                approvals.resolve(event.data["request_id"], decision=approvals.APPROVE_ONCE)
        return events

    await answer_and_snapshot(_loop(tool, permissions.PermissionMode.APPROVE, uuid.uuid4()))
    assert seen_at_prompt == [[]]
    assert tool.calls == [{"step": 1}]


@pytest.mark.asyncio
async def test_denial_blocks_the_write_and_tells_the_model(redis_client) -> None:
    tool = WritingTool()
    events = await _drain(
        _loop(tool, permissions.PermissionMode.APPROVE, uuid.uuid4()),
        answer=approvals.DENY,
    )

    assert tool.calls == []
    errors = [e for e in events if e.type == "tool_result" and e.data.get("is_error")]
    assert len(errors) == 1
    assert errors[0].data["result"]["error_kind"] == "permission_denied"
    # Retrying cannot change the operator's mind, so the model is told not to.
    assert errors[0].data["result"]["retryable"] is False
    assert "declined" in errors[0].data["result"]["error"]


@pytest.mark.asyncio
async def test_denial_reaches_the_model_history(redis_client) -> None:
    loop = _loop(WritingTool(), permissions.PermissionMode.APPROVE, uuid.uuid4())
    await _drain(loop, answer=approvals.DENY)
    tool_messages = [m for m in loop.full_messages if m.get("role") == "tool"]
    assert len(tool_messages) == 1
    assert "permission_denied" in tool_messages[0]["content"]


@pytest.mark.asyncio
async def test_plan_mode_blocks_without_prompting(redis_client) -> None:
    tool = WritingTool()
    events = await _drain(_loop(tool, permissions.PermissionMode.PLAN, uuid.uuid4()))

    assert tool.calls == []
    assert [e.type for e in events].count("approval_request") == 0
    errors = [e for e in events if e.type == "tool_result" and e.data.get("is_error")]
    assert "plan mode" in errors[0].data["result"]["error"]


@pytest.mark.asyncio
async def test_session_approval_is_not_asked_twice(redis_client) -> None:
    """Approving for the run silences the same subject on later calls."""
    tool = WritingTool()
    loop = _loop(tool, permissions.PermissionMode.APPROVE, uuid.uuid4())
    loop._client = FakeClient(  # type: ignore[attr-defined]
        [
            [_chunk(tool_call=_tool_call("call-1", "write_records", '{"step": 1}'))],
            [_chunk(tool_call=_tool_call("call-2", "write_records", '{"step": 2}'))],
            [_chunk(text="Done.")],
        ]
    )
    events = await _drain(loop, answer=approvals.APPROVE_SESSION)

    assert [e.type for e in events].count("approval_request") == 1
    assert tool.calls == [{"step": 1}, {"step": 2}]


@pytest.mark.asyncio
async def test_session_approval_does_not_cover_another_tool(redis_client) -> None:
    """A shared subject string is not authority for a different tool."""

    class OtherWritingTool(WritingTool):
        def __init__(self) -> None:
            super().__init__()
            self._name = "delete_records"

    first = WritingTool()
    second = OtherWritingTool()
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[first, second],
        system_prompt="Agent test prompt",
        conversation_id=uuid.uuid4(),
        permission_mode=permissions.PermissionMode.APPROVE,
    )
    loop._client = FakeClient(  # type: ignore[attr-defined]
        [
            [_chunk(tool_call=_tool_call("call-1", "write_records", '{"step": 1}'))],
            [_chunk(tool_call=_tool_call("call-2", "delete_records", '{"step": 2}'))],
            [_chunk(text="Done.")],
        ]
    )

    events = await _drain(loop, answer=approvals.APPROVE_SESSION)

    assert [event.type for event in events].count("approval_request") == 2
    assert first.calls == [{"step": 1}]
    assert second.calls == [{"step": 2}]


@pytest.mark.asyncio
async def test_session_approval_does_not_cover_irreversible_action(
    redis_client,
) -> None:
    """A reversible write cannot silently authorize a later destructive one."""

    class SometimesIrreversibleTool(WritingTool):
        def preview(self, tool_input: dict) -> ToolPreview:
            preview = super().preview(tool_input)
            return ToolPreview(
                summary=preview.summary,
                subject=preview.subject,
                details=preview.details,
                reversible=tool_input.get("step") != "delete",
            )

    tool = SometimesIrreversibleTool()
    loop = _loop(tool, permissions.PermissionMode.APPROVE, uuid.uuid4())
    loop._client = FakeClient(  # type: ignore[attr-defined]
        [
            [_chunk(tool_call=_tool_call("call-1", "write_records", '{"step": 1}'))],
            [
                _chunk(
                    tool_call=_tool_call(
                        "call-2",
                        "write_records",
                        '{"step": "delete"}',
                    )
                )
            ],
            [_chunk(text="Done.")],
        ]
    )

    events = await _drain(loop, answer=approvals.APPROVE_SESSION)

    assert [event.type for event in events].count("approval_request") == 2
    assert tool.calls == [{"step": 1}, {"step": "delete"}]


@pytest.mark.asyncio
async def test_timeout_blocks_rather_than_applying(redis_client, monkeypatch) -> None:
    # An operator who never answers must not result in a silent write.
    monkeypatch.setattr(approvals, "DEFAULT_WAIT_SECONDS", 1)

    async def instant_timeout(request, *, wait_seconds=1):
        return approvals.ApprovalOutcome(decision=approvals.TIMEOUT)

    monkeypatch.setattr(approvals, "await_decision", instant_timeout)

    tool = WritingTool()
    events = await _drain(_loop(tool, permissions.PermissionMode.APPROVE, uuid.uuid4()))

    assert tool.calls == []
    errors = [e for e in events if e.type == "tool_result" and e.data.get("is_error")]
    assert "did not answer in time" in errors[0].data["result"]["error"]


@pytest.mark.asyncio
async def test_read_tools_are_never_prompted(redis_client) -> None:
    class ReadTool(RecordingTool):
        def is_read_only(self) -> bool:
            return True

    tool = ReadTool()
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=[tool],
        system_prompt="Agent test prompt",
        conversation_id=uuid.uuid4(),
        permission_mode=permissions.PermissionMode.APPROVE,
    )
    loop._client = FakeClient(  # type: ignore[attr-defined]
        [
            [_chunk(tool_call=_tool_call("call-1", "record_qda_step", '{"step": 1}'))],
            [_chunk(text="Done.")],
        ]
    )
    events = [e async for e in loop.run([{"role": "user", "content": "read"}])]
    assert [e.type for e in events].count("approval_request") == 0
    assert tool.calls == [{"step": 1}]


@pytest.mark.asyncio
async def test_a_broken_preview_blocks_instead_of_applying(redis_client) -> None:
    """A preview that raises must not become an unreviewed mutation."""

    class BadPreviewTool(WritingTool):
        def preview(self, tool_input: dict) -> ToolPreview:
            raise RuntimeError("preview exploded")

    tool = BadPreviewTool()
    events = await _drain(_loop(tool, permissions.PermissionMode.APPROVE, uuid.uuid4()))

    assert tool.calls == []
    errors = [e for e in events if e.type == "tool_result" and e.data.get("is_error")]
    assert errors and "did not describe" in errors[0].data["result"]["error"]


@pytest.mark.asyncio
async def test_unknown_mode_defaults_to_prompting(redis_client) -> None:
    tool = WritingTool()
    loop = _loop(tool, "nonsense-mode", uuid.uuid4())

    async def run_briefly():
        return await _drain(loop, answer=approvals.DENY)

    events = await asyncio.wait_for(run_briefly(), timeout=10)
    assert [e.type for e in events].count("approval_request") == 1
    assert tool.calls == []


class ReadingTool(RecordingTool):
    def __init__(self) -> None:
        super().__init__(name="read_records")


def _recorded_loop(tools, streams, recorder):
    loop = AgentLoop(
        api_key="test-key",
        model="test-model",
        tools=tools,
        system_prompt="Agent test prompt",
        conversation_id=uuid.uuid4(),
        permission_mode=permissions.PermissionMode.AUTO,
        mutation_recorder=recorder,
    )
    loop._client = FakeClient(streams)  # type: ignore[attr-defined]
    return loop


@pytest.mark.asyncio
async def test_an_allowed_change_is_recorded_before_it_runs(redis_client) -> None:
    """The write-ahead record is what lets an interrupted run prove it changed
    nothing, so it has to land before the tool does anything, and a read
    must not count as a change."""
    writer, reader = WritingTool(), ReadingTool()
    recorded: list[tuple[str, str, list]] = []

    def recorder(tool_name: str, mutation_kind: str) -> None:
        recorded.append((tool_name, mutation_kind, list(writer.calls)))

    streams = [
        [_chunk(tool_call=_tool_call("call-1", "read_records", '{"step": 0}'))],
        [_chunk(tool_call=_tool_call("call-2", "write_records", '{"step": 1}'))],
        [_chunk(text="Done.")],
    ]
    await _drain(_recorded_loop([writer, reader], streams, recorder))

    assert recorded == [("write_records", "ontology_write", [])]
    assert writer.calls == [{"step": 1}]
    assert reader.calls == [{"step": 0}]


@pytest.mark.asyncio
async def test_a_change_that_could_not_be_recorded_is_refused(redis_client) -> None:
    writer = WritingTool()

    def recorder(tool_name: str, mutation_kind: str) -> None:
        raise RuntimeError("database unavailable")

    events = await _drain(_recorded_loop([writer], _streams(), recorder))

    assert writer.calls == []
    errors = [e for e in events if e.type == "tool_result" and e.data.get("is_error")]
    assert len(errors) == 1
    assert "could not be recorded" in errors[0].data["result"]["error"]
