"""A provider that breaks off mid-answer costs a few seconds, not the person's turn."""

from __future__ import annotations

import json
from typing import Any

import httpx
import openai
import pytest
from websockets.asyncio.server import ServerConnection, serve

from backend.core.agent.loop import runner as runner_module
from backend.core.agent.loop.error_messages import PROVIDER_INTERRUPTED_MESSAGE
from backend.core.agent.loop.interrupted import (
    STEP_RETRY_WAITS_S,
    UNREACHABLE_RETRY_WAITS_S,
    ResponsesInterrupted,
)
from backend.core.agent.loop.runner import AgentLoop
from backend.tests.core.agent.agent_loop_regression_helpers import FakeClient, _chunk
from backend.tests.core.agent.test_responses_session_recovery import complete, drain, session_for


class _BreaksOff:
    """A chunk that never arrives: reading it raises what the transport raised."""

    @property
    def usage(self) -> Any:
        raise ResponsesInterrupted("server_error")


@pytest.fixture
def waits(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    slept: list[float] = []

    async def sleep(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(runner_module.asyncio, "sleep", sleep)
    return slept


def _loop(streams: list[Any]) -> tuple[AgentLoop, FakeClient]:
    client = FakeClient(streams)
    loop = AgentLoop(
        api_key="test-key", model="test-model", tools=[], system_prompt="Agent test prompt"
    )
    loop._client = client  # type: ignore[attr-defined]
    return loop, client


def _shown(events: list[Any]) -> str:
    """The text left on screen, as the page applies the stream."""
    text = ""
    for event in events:
        if event.type == "text_delta":
            text += event.data["text"]
        elif event.type == "text_final":
            text = event.data["text"]
    return text


async def _run(loop: AgentLoop) -> list[Any]:
    return [event async for event in loop.run([{"role": "user", "content": "go"}])]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_step_that_breaks_off_is_asked_again(waits: list[float]) -> None:
    loop, client = _loop(
        [[_chunk(text="The app is al"), _BreaksOff()], [_chunk(text="The app is ready.")]]
    )

    events = await _run(loop)

    assert not [event for event in events if event.type == "error"]
    assert _shown(events) == "The app is ready."
    phases = [event.data["phase"] for event in events if event.type == "agent_phase"]
    assert phases == ["thinking", "waiting", "waiting"]
    first, second = client.completions.messages_seen
    assert first == second
    assert waits == [STEP_RETRY_WAITS_S[0]]


@pytest.mark.unit
@pytest.mark.asyncio
async def test_an_outage_of_minutes_ends_in_one_answer(waits: list[float]) -> None:
    failed = [[_chunk(text="The records are loaded."), _BreaksOff()] for _ in STEP_RETRY_WAITS_S]
    loop, client = _loop([*failed, [_chunk(text="The app is ready.")]])

    events = await _run(loop)

    assert not [event for event in events if event.type == "error"]
    assert _shown(events) == "The app is ready."
    cleared = {"text": "", "replaces_stream": True}
    finals = [event.data for event in events if event.type == "text_final"]
    assert finals[:-1] == [cleared] * len(STEP_RETRY_WAITS_S)
    assert waits == list(STEP_RETRY_WAITS_S)
    assert sum(waits) > 240
    assert len(client.completions.messages_seen) == len(STEP_RETRY_WAITS_S) + 1


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_provider_that_cannot_be_reached_is_reported_sooner(
    waits: list[float],
) -> None:
    down = openai.APIConnectionError(request=httpx.Request("POST", "https://provider.example"))
    loop, client = _loop([down] * 4)

    events = await _run(loop)

    (error,) = [event for event in events if event.type == "error"]
    assert error.data["message"] == PROVIDER_INTERRUPTED_MESSAGE
    assert error.data["code"] == "run_interrupted"
    assert waits == list(UNREACHABLE_RETRY_WAITS_S)
    assert len(client.completions.messages_seen) == 4


@pytest.mark.unit
@pytest.mark.asyncio
async def test_a_refused_request_is_not_repeated(waits: list[float]) -> None:
    loop, client = _loop([ValueError("bad request")])

    events = await _run(loop)

    (error,) = [event for event in events if event.type == "error"]
    assert "code" not in error.data
    assert waits == []
    assert len(client.completions.messages_seen) == 1


@pytest.mark.asyncio
async def test_the_repeated_request_carries_the_whole_context() -> None:
    requests: list[dict[str, Any]] = []

    async def provider(socket: ServerConnection) -> None:
        async for raw in socket:
            requests.append(json.loads(raw))
            if len(requests) == 2:
                await socket.send(json.dumps({"type": "response.output_text.delta", "delta": "Al"}))
                await socket.send(
                    json.dumps({"type": "error", "error": {"code": "server_error", "message": "x"}})
                )
            else:
                await complete(socket, f"resp-{len(requests)}")

    async with serve(provider, "127.0.0.1", 0) as server:
        session = session_for(server.sockets[0].getsockname()[1])
        first = [{"role": "user", "content": "Start."}]
        await drain(session, first)
        second = [
            *first,
            {"role": "assistant", "content": "Ready."},
            {"role": "user", "content": "Go on."},
        ]
        with pytest.raises(ResponsesInterrupted):
            await drain(session, second)
        await drain(session, second)
        await session.close()

    assert requests[1]["previous_response_id"] == "resp-1"
    assert "previous_response_id" not in requests[2]
    sent = json.dumps(requests[2]["input"])
    assert [sent.count(text) for text in ("Start.", "Ready.", "Go on.")] == [1, 1, 1]
