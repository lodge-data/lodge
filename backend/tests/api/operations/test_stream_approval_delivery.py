"""Prompts raised inside a running tool reach the client, and settle.

The runner yields approval_request/approval_resolved for tools it gates
itself. A prompt raised *inside* execute() -- sandbox egress hitting an
unapproved host -- cannot: the runner is blocked. The heartbeat wrapper
is the only thing still ticking, so it carries both halves.

The settle half is the one that bit: the card deliberately does not
settle optimistically, so without an approval_resolved an operator who
clicked Approve watched a spinner for the rest of the run while the
fetch quietly succeeded behind it.
"""

import asyncio
import uuid

import pytest

from backend.api.research.stream import _with_heartbeat
from backend.core.agent import approvals
from backend.core.agent.events import AgentEvent

pytestmark = pytest.mark.unit


async def _drain(gen, *, stop_after: int, timeout: float = 5.0):
    events = []

    async def pump():
        async for event in gen:
            events.append(event)
            if len(events) >= stop_after:
                return

    await asyncio.wait_for(pump(), timeout=timeout)
    return events


async def _silent_source(hold: float):
    """A run that produces nothing for a while -- a blocked tool."""
    await asyncio.sleep(hold)
    yield AgentEvent(type="text", data={"text": "done"})


async def test_prompt_raised_inside_a_tool_reaches_the_client(redis_client) -> None:
    conversation_id = uuid.uuid4()
    request = approvals.create_request(
        conversation_id,
        kind="network_host",
        subject="uwbadgers.com",
        reason="fetch the roster",
    )

    events = await _drain(
        _with_heartbeat(
            _silent_source(1.0), interval=0.05, conversation_id=conversation_id
        ),
        stop_after=1,
    )
    approval_events = [e for e in events if e.type == "approval_request"]
    assert approval_events, [e.type for e in events]
    assert approval_events[0].data["request_id"] == request.request_id
    assert approval_events[0].data["subject"] == "uwbadgers.com"


async def test_answering_settles_the_card(redis_client) -> None:
    conversation_id = uuid.uuid4()
    request = approvals.create_request(
        conversation_id,
        kind="network_host",
        subject="uwbadgers.com",
        reason="fetch the roster",
    )

    seen: list[AgentEvent] = []

    async def run():
        gen = _with_heartbeat(
            _silent_source(3.0), interval=0.05, conversation_id=conversation_id
        )
        async for event in gen:
            seen.append(event)
            if event.type == "approval_request":
                # The operator answers; the waiting thread consumes the
                # decision and the envelope stops being pending.
                approvals.resolve(
                    request.request_id, decision=approvals.APPROVE_SESSION
                )
                approvals._discard(request)
            if event.type == "approval_resolved":
                return

    await asyncio.wait_for(run(), timeout=5.0)

    resolved = [e for e in seen if e.type == "approval_resolved"]
    assert resolved, [e.type for e in seen]
    assert resolved[0].data["request_id"] == request.request_id
    assert resolved[0].data["decision"] == approvals.APPROVE_SESSION


async def test_a_prompt_is_announced_once(redis_client) -> None:
    conversation_id = uuid.uuid4()
    approvals.create_request(
        conversation_id,
        kind="network_host",
        subject="uwbadgers.com",
        reason="fetch the roster",
    )

    events = await _drain(
        _with_heartbeat(
            _silent_source(0.6), interval=0.05, conversation_id=conversation_id
        ),
        stop_after=8,
    )
    announced = [e for e in events if e.type == "approval_request"]
    assert len(announced) == 1, f"re-announced {len(announced)} times"

@pytest.mark.parametrize("terminal_event", ["done", "text"])
async def test_nested_prompt_settles_when_run_finishes_between_polls(
    redis_client, terminal_event: str
) -> None:
    conversation_id = uuid.uuid4()
    request = approvals.create_request(
        conversation_id, kind="asset_state", subject="app", reason="Update app"
    )
    finish = asyncio.Event()

    async def source():
        await finish.wait()
        yield AgentEvent(type=terminal_event, data={})

    seen = []
    async for event in _with_heartbeat(source(), interval=0.01, conversation_id=conversation_id):
        seen.append(event)
        if event.type == "approval_request":
            approvals.resolve(request.request_id, decision=approvals.DENY)
            approvals._discard(request)
            finish.set()

    resolved = [event for event in seen if event.type == "approval_resolved"]
    assert len(resolved) == 1
    assert resolved[0].data == {"request_id": request.request_id, "decision": approvals.DENY}
    if terminal_event == "done":
        assert seen.index(resolved[0]) < next(
            i for i, event in enumerate(seen) if event.type == "done"
        )


async def test_terminal_event_does_not_announce_a_new_pending_request(redis_client) -> None:
    conversation_id = uuid.uuid4()
    approvals.create_request(conversation_id, kind="asset_state", subject="app", reason="Update")

    async def source():
        yield AgentEvent(type="done", data={})

    seen = [
        event
        async for event in _with_heartbeat(source(), interval=1, conversation_id=conversation_id)
    ]
    assert [event.type for event in seen] == ["done"]
