"""Exercise stalled Responses streams against a real local WebSocket server."""

from __future__ import annotations

import asyncio
import json
import time
from typing import Any

import pytest
from websockets.asyncio.server import ServerConnection, serve

from backend.core.agent.loop import responses_session, responses_socket
from backend.core.agent.loop.error_messages import STREAM_STALLED_MESSAGE, _agent_error_message
from backend.core.agent.loop.responses_session import (
    ResponsesWebSocketSession,
    ResponsesWebSocketUnavailable,
)
from backend.core.agent.loop.responses_socket import ResponsesStreamStalled


@pytest.fixture
def short_silence(monkeypatch: pytest.MonkeyPatch) -> None:
    async def read(socket: Any) -> dict[str, Any]:
        return await responses_socket.next_event(socket, idle_timeout=0.05)

    monkeypatch.setattr(responses_session, "next_event", read)


def session_for(port: int) -> ResponsesWebSocketSession:
    return ResponsesWebSocketSession(
        api_key="fixture",
        base_url=f"http://127.0.0.1:{port}/v1",
        provider="openai",
        model="gpt-test",
        instructions="Work.",
        prompt_cache_key="recovery-fixture",
        compact_threshold=100_000,
        supports_reasoning=True,
    )


async def drain(session: ResponsesWebSocketSession, messages: list[dict]) -> list[Any]:
    stream = await session.create_stream(messages=messages, tools=[], max_output_tokens=100)
    return [chunk async for chunk in stream]


async def complete(socket: ServerConnection, response_id: str = "resp-done") -> None:
    await socket.send(json.dumps({"type": "response.output_text.delta", "delta": "Ready."}))
    await socket.send(
        json.dumps(
            {
                "type": "response.completed",
                "response": {
                    "id": response_id,
                    "output": [
                        {
                            "type": "message",
                            "role": "assistant",
                            "content": [{"type": "output_text", "text": "Ready."}],
                        }
                    ],
                },
            }
        )
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("hidden_progress", [False, True])
@pytest.mark.parametrize("fault", ["silence", "age_limit", "clean_close"])
async def test_silence_reconnects_with_complete_tool_history(
    short_silence: None,
    hidden_progress: bool,
    fault: str,
) -> None:
    requests = []

    async def handler(socket: ServerConnection) -> None:
        requests.append(json.loads(await socket.recv()))
        if len(requests) == 1:
            if hidden_progress:
                await socket.send(
                    json.dumps(
                        {
                            "type": "response.output_item.added",
                            "item": {"type": "reasoning", "id": "rs-incomplete"},
                        }
                    )
                )
            if fault == "age_limit":
                await socket.send(
                    json.dumps(
                        {"type": "error", "error": {"code": "websocket_connection_limit_reached"}}
                    )
                )
            elif fault == "clean_close":
                await socket.close()
            await socket.wait_closed()
        else:
            await complete(socket)

    messages = [
        {"role": "user", "content": "Load my tables."},
        {
            "role": "assistant",
            "content": None,
            "tool_calls": [
                {
                    "id": "call-load",
                    "type": "function",
                    "function": {
                        "name": "materialize_table_mapping",
                        "arguments": '{"mapping_id":"m1"}',
                    },
                }
            ],
        },
        {"role": "tool", "tool_call_id": "call-load", "content": '{"status":"completed"}'},
    ]
    async with serve(handler, "127.0.0.1", 0) as server:
        session = session_for(server.sockets[0].getsockname()[1])
        try:
            chunks = await drain(session, messages)
            assert chunks[0].choices[0].delta.content == "Ready."
            assert len(requests) == 2
            assert requests[1]["input"] == requests[0]["input"]
            assert any(i.get("type") == "function_call_output" for i in requests[1]["input"])
            assert "previous_response_id" not in requests[1]
            assert "rs-incomplete" not in json.dumps(session.checkpoint_state())
        finally:
            await session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "partial_event",
    [
        {"type": "response.output_text.delta", "delta": "Working"},
        {
            "type": "response.output_item.added",
            "output_index": 0,
            "item": {
                "type": "function_call",
                "call_id": "call-write",
                "name": "write",
                "arguments": "",
            },
        },
    ],
)
async def test_partial_output_is_not_replayed(short_silence: None, partial_event: dict) -> None:
    requests = []

    async def handler(socket: ServerConnection) -> None:
        requests.append(json.loads(await socket.recv()))
        await socket.send(json.dumps(partial_event))
        await socket.wait_closed()

    async with serve(handler, "127.0.0.1", 0) as server:
        session = session_for(server.sockets[0].getsockname()[1])
        try:
            with pytest.raises(ResponsesStreamStalled) as error:
                await drain(session, [{"role": "user", "content": "Work."}])
            assert _agent_error_message(error.value) == STREAM_STALLED_MESSAGE
            assert len(requests) == 1
            assert session._socket is None
            assert session._previous_response_id is None
        finally:
            await session.close()


@pytest.mark.asyncio
async def test_two_silent_connections_exhaust_bounded_retry(short_silence: None) -> None:
    requests = []

    async def handler(socket: ServerConnection) -> None:
        requests.append(await socket.recv())
        await socket.wait_closed()

    async with serve(handler, "127.0.0.1", 0) as server:
        session = session_for(server.sockets[0].getsockname()[1])
        try:
            with pytest.raises(ResponsesWebSocketUnavailable, match="stalled twice"):
                await asyncio.wait_for(drain(session, [{"role": "user", "content": "Work."}]), 2)
            assert len(requests) == 2
        finally:
            await session.close()


@pytest.mark.asyncio
async def test_old_connection_rotates_and_replays_canonical_context() -> None:
    requests = []
    connections = []

    async def handler(socket: ServerConnection) -> None:
        connections.append(socket)
        async for raw in socket:
            requests.append(json.loads(raw))
            await complete(socket, f"resp-{len(requests)}")

    async with serve(handler, "127.0.0.1", 0) as server:
        session = session_for(server.sockets[0].getsockname()[1])
        try:
            messages = [{"role": "user", "content": "Work."}]
            await drain(session, messages)
            session._socket_opened_at = time.monotonic() - 3600
            messages += [
                {"role": "assistant", "content": "Ready."},
                {"role": "user", "content": "Continue."},
            ]
            await drain(session, messages)
            assert len(connections) == 2
            assert "previous_response_id" not in requests[1]
            assert "Continue." in json.dumps(requests[1]["input"])
            assert "Ready." in json.dumps(requests[1]["input"])
            assert len(requests[1]["input"]) == 3
        finally:
            await session.close()


@pytest.mark.asyncio
async def test_waiting_receive_can_be_cancelled_without_retry() -> None:
    received = asyncio.Event()
    requests = []

    async def handler(socket: ServerConnection) -> None:
        requests.append(await socket.recv())
        received.set()
        await socket.wait_closed()

    async with serve(handler, "127.0.0.1", 0) as server:
        session = session_for(server.sockets[0].getsockname()[1])
        task = asyncio.create_task(drain(session, [{"role": "user", "content": "Work."}]))
        try:
            await asyncio.wait_for(received.wait(), 2)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            assert len(requests) == 1
        finally:
            await session.close()


@pytest.mark.asyncio
async def test_active_stream_may_outlast_one_idle_interval(short_silence: None) -> None:
    async def handler(socket: ServerConnection) -> None:
        await socket.recv()
        for _ in range(5):
            await socket.send(json.dumps({"type": "response.in_progress"}))
            await asyncio.sleep(0.02)
        await complete(socket)

    async with serve(handler, "127.0.0.1", 0) as server:
        session = session_for(server.sockets[0].getsockname()[1])
        try:
            chunks = await drain(session, [{"role": "user", "content": "Work."}])
            assert chunks[0].choices[0].delta.content == "Ready."
        finally:
            await session.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("code,recovers", [("rate_limit_exceeded", True), ("quota_gone", False)])
async def test_a_rate_limit_is_waited_out_before_any_output(
    monkeypatch: pytest.MonkeyPatch, code: str, recovers: bool
) -> None:
    requests = []
    monkeypatch.setattr(responses_session, "_RATE_LIMIT_WAITS_S", (0.0, 0.0))

    async def handler(socket: ServerConnection) -> None:
        async for raw in socket:
            requests.append(json.loads(raw))
            if len(requests) < 3:
                await socket.send(json.dumps({"type": "error", "error": {"code": code}}))
            else:
                await complete(socket)

    async with serve(handler, "127.0.0.1", 0) as server:
        session = session_for(server.sockets[0].getsockname()[1])
        messages = [{"role": "user", "content": "Build it."}]
        try:
            if recovers:
                assert await drain(session, messages)
                assert len(requests) == 3
                assert requests[0]["input"] == requests[2]["input"]
            else:
                with pytest.raises(RuntimeError, match=code):
                    await drain(session, messages)
                assert len(requests) == 1
        finally:
            await session.close()


@pytest.mark.asyncio
async def test_a_rate_limit_that_never_clears_is_reported(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(responses_session, "_RATE_LIMIT_WAITS_S", (0.0,))

    async def handler(socket: ServerConnection) -> None:
        async for _raw in socket:
            await socket.send(json.dumps({"type": "error", "error": {"type": "too_many_requests"}}))

    async with serve(handler, "127.0.0.1", 0) as server:
        session = session_for(server.sockets[0].getsockname()[1])
        try:
            with pytest.raises(responses_session.ResponsesRateLimited):
                await drain(session, [{"role": "user", "content": "Build it."}])
        finally:
            await session.close()
