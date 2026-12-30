"""Standalone provider compaction fallback for persistent Responses sessions."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from websockets.asyncio.server import ServerConnection, serve

from backend.core.agent.loop.responses_compaction import CompactionResult
from backend.core.agent.loop.responses_session import (
    ResponsesHostCompactionRequired,
    ResponsesWebSocketSession,
)

pytestmark = pytest.mark.unit


def test_chatgpt_codex_uses_provider_specific_compaction_ceiling() -> None:
    session = ResponsesWebSocketSession(
        api_key="",
        base_url=None,
        provider="chatgpt_codex",
        model="gpt-test",
        instructions="Preserve state.",
        prompt_cache_key="threshold-test",
        compact_threshold=360_000,
        supports_reasoning=False,
    )

    assert session.effective_compact_threshold == 200_000


async def _drain(stream: AsyncIterator[Any]) -> None:
    async for _chunk in stream:
        pass


def _tool_schema() -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": "record_work",
            "description": "Record work",
            "parameters": {"type": "object", "properties": {}},
        },
    }


def _assistant_call() -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": None,
        "tool_calls": [
            {
                "id": "call-1",
                "type": "function",
                "function": {"name": "record_work", "arguments": "{}"},
            }
        ],
    }


class _CompactResponse:
    def __init__(self, output: list[dict[str, Any]] | None, error: Exception | None) -> None:
        self._output = output
        self._error = error

    def raise_for_status(self) -> None:
        if self._error is not None:
            raise self._error

    def json(self) -> dict[str, Any]:
        return {"output": self._output}


class _CompactClient:
    def __init__(
        self,
        requests: list[dict[str, Any]],
        output: list[dict[str, Any]] | None,
        error: Exception | None = None,
        **_kwargs: Any,
    ) -> None:
        self._requests = requests
        self._output = output
        self._error = error

    async def __aenter__(self) -> "_CompactClient":
        return self

    async def __aexit__(self, *_args: Any) -> None:
        return None

    async def post(self, url: str, **kwargs: Any) -> _CompactResponse:
        self._requests.append({"url": url, **kwargs})
        return _CompactResponse(self._output, self._error)


async def _run_two_turns(
    monkeypatch: pytest.MonkeyPatch,
    *,
    compact_output: list[dict[str, Any]] | None,
    compact_error: Exception | None = None,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], ResponsesWebSocketSession]:
    websocket_requests: list[dict[str, Any]] = []
    compact_requests: list[dict[str, Any]] = []

    def client_factory(**kwargs: Any) -> _CompactClient:
        return _CompactClient(compact_requests, compact_output, compact_error, **kwargs)

    monkeypatch.setattr(
        "backend.core.agent.loop.responses_compaction.httpx.AsyncClient", client_factory
    )

    async def handler(socket: ServerConnection) -> None:
        async for raw in socket:
            request = json.loads(raw)
            websocket_requests.append(request)
            turn = len(websocket_requests)
            output = (
                [
                    {
                        "type": "function_call",
                        "call_id": "call-1",
                        "name": "record_work",
                        "arguments": "{}",
                    }
                ]
                if turn == 1
                else []
            )
            if turn == 1:
                await socket.send(
                    json.dumps(
                        {
                            "type": "response.output_item.added",
                            "output_index": 0,
                            "item": output[0],
                        }
                    )
                )
                output = []
            await socket.send(
                json.dumps(
                    {
                        "type": "response.completed",
                        "response": {
                            "id": f"resp-{turn}",
                            "status": "completed",
                            "output": output,
                            "usage": {"input_tokens": "100", "output_tokens": 1},
                        },
                    }
                )
            )

    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        session = ResponsesWebSocketSession(
            api_key="test-key",
            base_url=f"http://127.0.0.1:{port}/v1",
            provider="openai",
            model="gpt-test",
            instructions="Preserve all state.",
            prompt_cache_key="standalone-compaction-test",
            compact_threshold=50,
            supports_reasoning=False,
        )
        first_messages = [{"role": "user", "content": "Run it."}]
        await _drain(
            await session.create_stream(
                messages=first_messages,
                tools=[_tool_schema()],
                max_output_tokens=100,
            )
        )
        second = await session.create_stream(
            messages=[
                *first_messages,
                _assistant_call(),
                {"role": "tool", "tool_call_id": "call-1", "content": '{"ok":true}'},
            ],
            tools=[_tool_schema()],
            max_output_tokens=100,
        )
        try:
            await _drain(second)
        finally:
            await session.close()

    return websocket_requests, compact_requests, session


@pytest.mark.asyncio
async def test_threshold_fallback_replays_complete_compacted_window(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    compacted = [
        {"type": "message", "role": "user", "content": "retained state"},
        {
            "type": "compaction_summary",
            "id": "cmp-1",
            "encrypted_content": "opaque-provider-state",
        },
    ]

    websocket, compact_requests, session = await _run_two_turns(
        monkeypatch, compact_output=compacted
    )

    assert len(compact_requests) == 1
    assert compact_requests[0]["url"].endswith("/v1/responses/compact")
    assert compact_requests[0]["json"]["instructions"] == "Preserve all state."
    assert compact_requests[0]["json"]["input"][-2]["type"] == "function_call"
    assert compact_requests[0]["json"]["input"][-1] == {
        "type": "function_call_output",
        "call_id": "call-1",
        "output": '{"ok":true}',
    }
    assert "previous_response_id" not in websocket[1]
    # A model resuming from the opaque summary alone tends to decide it has no
    # tools and end the turn, so the host says what is still true.
    *replayed, note = websocket[1]["input"]
    assert replayed == compacted
    assert note["role"] == "developer"
    assert "every tool you had is still available" in note["content"][0]["text"]
    assert websocket[1]["tools"]
    assert session.completed_standalone_compactions() == (compacted[-1],)


@pytest.mark.asyncio
async def test_a_second_compaction_keeps_one_note(monkeypatch: pytest.MonkeyPatch) -> None:
    summary = {"type": "compaction_summary", "id": "cmp-1", "encrypted_content": "opaque"}
    _, _, session = await _run_two_turns(monkeypatch, compact_output=[summary])
    note = session._canonical_items[-1]
    assert note["role"] == "developer"

    async def hands_the_note_back(**_kwargs: Any) -> CompactionResult:
        return CompactionResult(output=[note, summary])

    async def no_socket() -> None:
        return None

    monkeypatch.setattr(
        "backend.core.agent.loop.responses_session.compact_context", hands_the_note_back
    )
    monkeypatch.setattr(session, "_connect", no_socket)
    await session._compact_canonical_context()

    assert session._canonical_items == [summary, note]


@pytest.mark.asyncio
async def test_compaction_failure_requests_host_fallback_before_oversized_send(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request = httpx.Request("POST", "https://example.test/responses/compact")
    error = httpx.ConnectError("synthetic failure", request=request)

    with pytest.raises(ResponsesHostCompactionRequired):
        await _run_two_turns(
            monkeypatch,
            compact_output=None,
            compact_error=error,
        )


@pytest.mark.asyncio
async def test_chatgpt_compacts_completed_tool_exchange_on_active_socket(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requests: list[dict[str, Any]] = []
    monkeypatch.setattr(
        "backend.core.agent.loop.responses_session.response_headers",
        lambda **_kwargs: {},
    )

    async def handler(socket: ServerConnection) -> None:
        async for raw in socket:
            request = json.loads(raw)
            requests.append(request)
            if request["input"][-1].get("type") == "compaction_trigger":
                await socket.send(
                    json.dumps(
                        {
                            "type": "response.output_item.added",
                            "output_index": 0,
                            "item": {"type": "compaction", "encrypted_content": ""},
                        }
                    )
                )
                await socket.send(
                    json.dumps(
                        {
                            "type": "response.output_item.done",
                            "output_index": 0,
                            "item": {
                                "type": "compaction",
                                "encrypted_content": "opaque-context",
                            },
                        }
                    )
                )
                response_id, output, usage = "resp-compact", [], {}
            elif len(requests) == 1:
                response_id = "resp-tool"
                call = {
                    "type": "function_call",
                    "call_id": "call-1",
                    "name": "record_work",
                    "arguments": "{}",
                }
                await socket.send(json.dumps({"type": "response.output_item.added", "item": call}))
                output = []
                usage = {"input_tokens": 100}
            else:
                response_id, output, usage = "resp-finish", [], {"input_tokens": 1}
            await socket.send(
                json.dumps(
                    {
                        "type": "response.completed",
                        "response": {
                            "id": response_id,
                            "output": output,
                            "usage": usage,
                        },
                    }
                )
            )

    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        session = ResponsesWebSocketSession(
            api_key="",
            base_url=f"http://127.0.0.1:{port}/backend-api/codex",
            provider="chatgpt_codex",
            model="gpt-test",
            instructions="Preserve state.",
            prompt_cache_key="native-compact",
            compact_threshold=50,
            supports_reasoning=False,
        )
        first = [{"role": "user", "content": "Run it."}]
        await _drain(
            await session.create_stream(
                messages=first, tools=[_tool_schema()], max_output_tokens=100
            )
        )
        await _drain(
            await session.create_stream(
                messages=[
                    *first,
                    _assistant_call(),
                    {"role": "tool", "tool_call_id": "call-1", "content": '{"ok":true}'},
                ],
                tools=[_tool_schema()],
                max_output_tokens=100,
            )
        )
        await session.close()

    assert len(requests) == 3
    compact_input = requests[1]["input"]
    assert compact_input[-3]["type"] == "function_call"
    assert compact_input[-2]["type"] == "function_call_output"
    assert compact_input[-1] == {"type": "compaction_trigger"}
    assert requests[2]["input"][-2] == {
        "type": "compaction",
        "encrypted_content": "opaque-context",
    }
    assert requests[2]["input"][-1]["role"] == "developer"
