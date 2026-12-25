"""Native Responses context reuse and compatibility fallback."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from types import SimpleNamespace
from typing import Any

import pytest
from websockets.asyncio.server import ServerConnection, serve

from backend.core.agent.loop import AgentLoop
from backend.core.agent.loop.model_session import NativeResponsesSession
from backend.core.agent.loop.responses_compaction import request_signature
from backend.core.agent.loop.responses_session import (
    ResponsesWebSocketSession,
    ResponsesWebSocketUnavailable,
    _flat_input,
    _safe_error_detail,
)

pytestmark = pytest.mark.unit


def test_request_signature_does_not_persist_tool_schemas() -> None:
    signature = request_signature(
        model="gpt-test",
        instructions="Work.",
        tools=[{"name": "large_tool", "description": "x" * 10_000}],
        supports_reasoning=True,
    )

    assert len(signature) == 64
    assert "large_tool" not in signature


def test_websocket_provider_error_is_bounded_and_redacted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("LODGE_DIAGNOSTIC_TOKEN", "sensitive-provider-token")

    detail = _safe_error_detail({"message": "token=sensitive-provider-token " + ("x" * 2_000)})

    assert "sensitive-provider-token" not in detail
    assert len(detail.encode("utf-8")) <= 1_000


def test_chatgpt_codex_payload_omits_unsupported_output_limit() -> None:
    session = ResponsesWebSocketSession(
        api_key="",
        base_url=None,
        provider="chatgpt_codex",
        model="gpt-test",
        instructions="Work.",
        prompt_cache_key="conversation-codex",
        compact_threshold=90_000,
        supports_reasoning=True,
    )

    payload = session._payload(
        request_input=[],
        previous_response_id=None,
        tools=[],
        max_output_tokens=1_000,
    )

    assert "max_output_tokens" not in payload


def _tool_schema(name: str) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": "Record work",
            "parameters": {"type": "object", "properties": {}},
        },
    }


def _assistant_tool_call() -> dict[str, Any]:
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


async def _drain(stream: AsyncIterator[Any]) -> list[Any]:
    return [chunk async for chunk in stream]


@pytest.mark.asyncio
async def test_websocket_reuses_response_context_and_preserves_reasoning() -> None:
    requests: list[dict[str, Any]] = []

    async def handler(socket: ServerConnection) -> None:
        async for raw in socket:
            request = json.loads(raw)
            requests.append(request)
            turn = len(requests)
            if turn == 1:
                await socket.send(
                    json.dumps(
                        {
                            "type": "response.output_item.added",
                            "output_index": 1,
                            "item": {
                                "type": "function_call",
                                "call_id": "call-1",
                                "name": "record_work",
                                "arguments": "",
                            },
                        }
                    )
                )
                await socket.send(
                    json.dumps(
                        {
                            "type": "response.function_call_arguments.delta",
                            "output_index": 1,
                            "delta": "{}",
                        }
                    )
                )
                output = [
                    {
                        "type": "reasoning",
                        "id": "rs-1",
                        "encrypted_content": "opaque-reasoning",
                        "summary": [],
                    },
                    {
                        "type": "function_call",
                        "call_id": "call-1",
                        "name": "record_work",
                        "arguments": "{}",
                    },
                ]
            else:
                text = "Done." if turn == 2 else "Still done."
                await socket.send(json.dumps({"type": "response.output_text.delta", "delta": text}))
                output = [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": text}],
                    }
                ]
            await socket.send(
                json.dumps(
                    {
                        "type": "response.completed",
                        "response": {
                            "id": f"resp-{turn}",
                            "status": "completed",
                            "output": output,
                            "usage": {
                                "input_tokens": 10,
                                "output_tokens": 2,
                                "total_tokens": 12,
                            },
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
            instructions="Work until done.",
            prompt_cache_key="conversation-1",
            compact_threshold=90_000,
            supports_reasoning=True,
        )
        tools = [_tool_schema("record_work")]
        first_messages = [{"role": "user", "content": "Run it."}]
        first = await session.create_stream(
            messages=first_messages, tools=tools, max_output_tokens=2_000
        )
        await _drain(first)

        second_messages = [
            *first_messages,
            _assistant_tool_call(),
            {"role": "tool", "tool_call_id": "call-1", "content": '{"ok":true}'},
        ]
        second = await session.create_stream(
            messages=second_messages, tools=tools, max_output_tokens=2_000
        )
        second_chunks = await _drain(second)

        third_messages = [
            *second_messages,
            {"role": "assistant", "content": "Done."},
            {"role": "user", "content": "Check once more."},
        ]
        third = await session.create_stream(
            messages=third_messages,
            tools=[*tools, _tool_schema("inspect_work")],
            max_output_tokens=2_000,
        )
        await _drain(third)
        await session.close()

    assert requests[0]["store"] is False
    assert requests[0]["stream"] is True
    assert requests[0]["instructions"] == "Work until done."
    assert requests[0]["input"] == [
        {"role": "user", "content": [{"type": "input_text", "text": "Run it."}]}
    ]
    assert requests[0]["tools"][0]["name"] == "record_work"
    assert requests[0]["parallel_tool_calls"] is True
    assert requests[0]["prompt_cache_key"] == "conversation-1"
    assert requests[0]["context_management"] == [
        {"type": "compaction", "compact_threshold": 90_000}
    ]
    assert "previous_response_id" not in requests[0]

    assert requests[1]["previous_response_id"] == "resp-1"
    assert requests[1]["input"] == [
        {"type": "function_call_output", "call_id": "call-1", "output": '{"ok":true}'}
    ]
    assert any(chunk.choices for chunk in second_chunks)

    assert "previous_response_id" not in requests[2]
    assert any(item.get("encrypted_content") == "opaque-reasoning" for item in requests[2]["input"])
    assert requests[2]["input"][-1]["content"] == [
        {"type": "input_text", "text": "Check once more."}
    ]


class _UnavailableNative:
    async def create_stream(self, **_kwargs: Any) -> AsyncIterator[Any]:
        async def failed() -> AsyncIterator[Any]:
            if False:
                yield None
            raise ResponsesWebSocketUnavailable("not supported")

        return failed()

    async def close(self) -> None:
        return None


class _FallbackChat:
    def __init__(self) -> None:
        self.calls = 0

    async def create_stream(self, **_kwargs: Any) -> AsyncIterator[Any]:
        self.calls += 1

        async def chunks() -> AsyncIterator[Any]:
            yield SimpleNamespace(choices=[], usage=None)

        return chunks()

    async def close(self) -> None:
        return None


@pytest.mark.asyncio
async def test_websocket_setup_failure_sticks_to_chat_fallback() -> None:
    fallback = _FallbackChat()
    session = NativeResponsesSession(_UnavailableNative(), fallback)  # type: ignore[arg-type]
    request = {
        "messages": [{"role": "user", "content": "run"}],
        "tools": [],
        "max_output_tokens": 100,
    }

    await _drain(await session.create_stream(**request))
    await _drain(await session.create_stream(**request))

    assert fallback.calls == 2
    assert session.manages_context is False


@pytest.mark.asyncio
async def test_missing_previous_response_reconnects_with_canonical_context() -> None:
    requests: list[dict[str, Any]] = []

    async def handler(socket: ServerConnection) -> None:
        async for raw in socket:
            request = json.loads(raw)
            requests.append(request)
            if len(requests) == 1:
                output = [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [{"type": "output_text", "text": "First."}],
                    }
                ]
                await socket.send(
                    json.dumps(
                        {
                            "type": "response.completed",
                            "response": {
                                "id": "resp-expired",
                                "status": "completed",
                                "output": output,
                            },
                        }
                    )
                )
            elif len(requests) == 2:
                await socket.send(
                    json.dumps(
                        {
                            "type": "error",
                            "error": {
                                "code": "previous_response_not_found",
                                "message": "expired",
                            },
                        }
                    )
                )
            else:
                await socket.send(
                    json.dumps(
                        {
                            "type": "response.completed",
                            "response": {
                                "id": "resp-recovered",
                                "status": "completed",
                                "output": [],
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
            instructions="Work.",
            prompt_cache_key="conversation-2",
            compact_threshold=90_000,
            supports_reasoning=False,
        )
        first_messages = [{"role": "user", "content": "First."}]
        await _drain(
            await session.create_stream(messages=first_messages, tools=[], max_output_tokens=100)
        )
        await _drain(
            await session.create_stream(
                messages=[
                    *first_messages,
                    {"role": "assistant", "content": "First."},
                    {"role": "user", "content": "Second."},
                ],
                tools=[],
                max_output_tokens=100,
            )
        )
        await session.close()

    assert requests[1]["previous_response_id"] == "resp-expired"
    assert "previous_response_id" not in requests[2]
    assert [item.get("role") for item in requests[2]["input"]] == [
        "user",
        "assistant",
        "user",
    ]


@pytest.mark.asyncio
async def test_missing_previous_response_replays_compaction_item_unchanged() -> None:
    requests: list[dict[str, Any]] = []
    compaction = {
        "type": "compaction",
        "id": "cmp-1",
        "encrypted_content": "opaque-provider-state",
        "provider_metadata": {"version": 7, "markers": ["alpha", "hotel"]},
    }

    async def handler(socket: ServerConnection) -> None:
        async for raw in socket:
            request = json.loads(raw)
            requests.append(request)
            if len(requests) == 1:
                await socket.send(
                    json.dumps(
                        {
                            "type": "response.completed",
                            "response": {
                                "id": "resp-compacted",
                                "status": "completed",
                                "output": [
                                    compaction,
                                    {
                                        "type": "message",
                                        "role": "assistant",
                                        "content": [{"type": "output_text", "text": "First."}],
                                    },
                                ],
                            },
                        }
                    )
                )
            elif len(requests) == 2:
                await socket.send(
                    json.dumps(
                        {
                            "type": "error",
                            "error": {
                                "code": "previous_response_not_found",
                                "message": "expired",
                            },
                        }
                    )
                )
            else:
                await socket.send(
                    json.dumps(
                        {
                            "type": "response.completed",
                            "response": {
                                "id": "resp-recovered",
                                "status": "completed",
                                "output": [],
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
            instructions="Work.",
            prompt_cache_key="conversation-compaction-recovery",
            compact_threshold=90_000,
            supports_reasoning=False,
        )
        first_messages = [{"role": "user", "content": "First."}]
        await _drain(
            await session.create_stream(messages=first_messages, tools=[], max_output_tokens=100)
        )
        await _drain(
            await session.create_stream(
                messages=[
                    *first_messages,
                    {"role": "assistant", "content": "First."},
                    {"role": "user", "content": "Recall alpha and hotel."},
                ],
                tools=[],
                max_output_tokens=100,
            )
        )
        await session.close()

    assert requests[1]["previous_response_id"] == "resp-compacted"
    assert "previous_response_id" not in requests[2]
    assert requests[2]["input"][0] == compaction
    assert requests[2]["input"][0] is not compaction
    assert requests[2]["input"][-1] == {
        "role": "user",
        "content": [{"type": "input_text", "text": "Recall alpha and hotel."}],
    }


def test_compacted_context_survives_process_checkpoint() -> None:
    compaction = {
        "type": "compaction",
        "id": "cmp-checkpoint",
        "encrypted_content": "opaque-provider-state",
    }
    before_tool_result = [
        {"role": "user", "content": "Run the audit."},
        _assistant_tool_call(),
    ]
    original = ResponsesWebSocketSession(
        api_key="test-key",
        base_url="http://unused/v1",
        provider="openai",
        model="gpt-test",
        instructions="Work.",
        prompt_cache_key="conversation-checkpoint",
        compact_threshold=90_000,
        supports_reasoning=False,
    )
    original._canonical_items = [compaction]
    original._canonical_is_standalone_compaction = True
    original._previous_response_id = "resp-before-checkpoint"
    original._request_signature = "same-signature"
    original._last_flat_input = _flat_input(before_tool_result)
    original._active_context_tokens = 88_000

    state = original.checkpoint_state()
    assert state is not None
    assert state["version"] == 3
    assert state["active_context_tokens"] == 88_000

    restored = ResponsesWebSocketSession(
        api_key="test-key",
        base_url="http://unused/v1",
        provider="openai",
        model="gpt-test",
        instructions="Work.",
        prompt_cache_key="conversation-checkpoint",
        compact_threshold=90_000,
        supports_reasoning=False,
        checkpoint_state=state,
    )
    request_input, previous_response_id = restored._request_input(
        [
            *before_tool_result,
            {"role": "tool", "tool_call_id": "call-1", "content": '{"ok":true}'},
        ],
        "same-signature",
    )

    assert previous_response_id == "resp-before-checkpoint"
    assert request_input == [
        {
            "type": "function_call_output",
            "call_id": "call-1",
            "output": '{"ok":true}',
        }
    ]
    assert restored._canonical_items[0] == compaction
    assert restored._active_context_tokens == 88_000


def test_response_chain_survives_process_checkpoint_before_compaction() -> None:
    before_tool_result = [
        {"role": "user", "content": "Run the audit."},
        _assistant_tool_call(),
    ]
    original = ResponsesWebSocketSession(
        api_key="test-key",
        base_url="http://unused/v1",
        provider="openai",
        model="gpt-test",
        instructions="Work.",
        prompt_cache_key="conversation-chain-checkpoint",
        compact_threshold=90_000,
        supports_reasoning=False,
    )
    original._previous_response_id = "resp-before-checkpoint"
    original._request_signature = "same-signature"
    original._last_flat_input = _flat_input(before_tool_result)

    state = original.checkpoint_state()
    assert state is not None
    assert state["canonical_items"] == []

    restored = ResponsesWebSocketSession(
        api_key="test-key",
        base_url="http://unused/v1",
        provider="openai",
        model="gpt-test",
        instructions="Work.",
        prompt_cache_key="conversation-chain-checkpoint",
        compact_threshold=90_000,
        supports_reasoning=False,
        checkpoint_state=state,
    )
    current = [
        *before_tool_result,
        {"role": "tool", "tool_call_id": "call-1", "content": '{"ok":true}'},
    ]
    request_input, previous_response_id = restored._request_input(
        current,
        "same-signature",
    )

    assert previous_response_id == "resp-before-checkpoint"
    assert request_input == [
        {
            "type": "function_call_output",
            "call_id": "call-1",
            "output": '{"ok":true}',
        }
    ]
    assert restored._canonical_items == _flat_input(current)


def test_response_chain_checkpoint_replays_full_history_when_signature_changed() -> None:
    messages = [{"role": "user", "content": "Run the audit."}]
    original = ResponsesWebSocketSession(
        api_key="test-key",
        base_url="http://unused/v1",
        provider="openai",
        model="gpt-test",
        instructions="Work.",
        prompt_cache_key="conversation-chain-signature",
        compact_threshold=90_000,
        supports_reasoning=False,
    )
    original._previous_response_id = "resp-before-checkpoint"
    original._request_signature = "old-signature"
    original._last_flat_input = _flat_input(messages)

    restored = ResponsesWebSocketSession(
        api_key="test-key",
        base_url="http://unused/v1",
        provider="openai",
        model="gpt-test",
        instructions="Work.",
        prompt_cache_key="conversation-chain-signature",
        compact_threshold=90_000,
        supports_reasoning=False,
        checkpoint_state=original.checkpoint_state(),
    )
    request_input, previous_response_id = restored._request_input(
        messages,
        "new-signature",
    )

    assert previous_response_id is None
    assert request_input == _flat_input(messages)


def test_checkpoint_state_replays_full_history_when_prefix_changed() -> None:
    original = ResponsesWebSocketSession(
        api_key="test-key",
        base_url="http://unused/v1",
        provider="openai",
        model="gpt-test",
        instructions="Work.",
        prompt_cache_key="conversation-checkpoint-mismatch",
        compact_threshold=90_000,
        supports_reasoning=False,
    )
    original._canonical_items = [
        {"type": "compaction", "encrypted_content": "opaque-provider-state"}
    ]
    original._last_flat_input = _flat_input([{"role": "user", "content": "Original."}])
    state = original.checkpoint_state()
    assert state is not None

    restored = ResponsesWebSocketSession(
        api_key="test-key",
        base_url="http://unused/v1",
        provider="openai",
        model="gpt-test",
        instructions="Work.",
        prompt_cache_key="conversation-checkpoint-mismatch",
        compact_threshold=90_000,
        supports_reasoning=False,
        checkpoint_state=state,
    )
    request_input, previous_response_id = restored._request_input(
        [{"role": "user", "content": "Edited."}],
        "new-signature",
    )

    assert previous_response_id is None
    assert request_input == [
        {"role": "user", "content": [{"type": "input_text", "text": "Edited."}]}
    ]


def test_checkpoint_state_refreshes_host_goal_context_without_losing_compaction() -> None:
    old_goal = '<lodge_internal_context source="goal">\nContinuation: 2\n</lodge_internal_context>'
    new_goal = '<lodge_internal_context source="goal">\nContinuation: 3\n</lodge_internal_context>'
    original = ResponsesWebSocketSession(
        api_key="test-key",
        base_url="http://unused/v1",
        provider="openai",
        model="gpt-test",
        instructions="Work.",
        prompt_cache_key="conversation-goal-refresh",
        compact_threshold=90_000,
        supports_reasoning=False,
    )
    original._canonical_items = [
        {"type": "compaction", "encrypted_content": "opaque-provider-state"}
    ]
    original._canonical_is_standalone_compaction = True
    original._last_flat_input = _flat_input([{"role": "user", "content": old_goal}])
    state = original.checkpoint_state()
    assert state is not None

    restored = ResponsesWebSocketSession(
        api_key="test-key",
        base_url="http://unused/v1",
        provider="openai",
        model="gpt-test",
        instructions="Work.",
        prompt_cache_key="conversation-goal-refresh",
        compact_threshold=90_000,
        supports_reasoning=False,
        checkpoint_state=state,
    )
    request_input, previous_response_id = restored._request_input(
        [{"role": "user", "content": new_goal}],
        "new-signature",
    )

    assert previous_response_id is None
    assert request_input[0]["type"] == "compaction"
    assert request_input[-1] == {
        "role": "user",
        "content": [{"type": "input_text", "text": new_goal}],
    }


def test_checkpoint_goal_refresh_follows_pending_tool_output() -> None:
    old_goal = '<lodge_internal_context source="goal">\nContinuation: 2\n</lodge_internal_context>'
    new_goal = '<lodge_internal_context source="goal">\nContinuation: 3\n</lodge_internal_context>'
    before_tool_result = [
        {"role": "user", "content": old_goal},
        _assistant_tool_call(),
    ]
    original = ResponsesWebSocketSession(
        api_key="test-key",
        base_url="http://unused/v1",
        provider="openai",
        model="gpt-test",
        instructions="Work.",
        prompt_cache_key="conversation-goal-tool-refresh",
        compact_threshold=90_000,
        supports_reasoning=False,
    )
    original._canonical_items = [
        {"type": "compaction", "encrypted_content": "opaque-provider-state"}
    ]
    original._previous_response_id = "resp-before-checkpoint"
    original._request_signature = "same-signature"
    original._last_flat_input = _flat_input(before_tool_result)

    restored = ResponsesWebSocketSession(
        api_key="test-key",
        base_url="http://unused/v1",
        provider="openai",
        model="gpt-test",
        instructions="Work.",
        prompt_cache_key="conversation-goal-tool-refresh",
        compact_threshold=90_000,
        supports_reasoning=False,
        checkpoint_state=original.checkpoint_state(),
    )
    request_input, previous_response_id = restored._request_input(
        [
            {"role": "user", "content": new_goal},
            _assistant_tool_call(),
            {"role": "tool", "tool_call_id": "call-1", "content": '{"ok":true}'},
        ],
        "same-signature",
    )

    assert previous_response_id == "resp-before-checkpoint"
    assert request_input[0]["type"] == "function_call_output"
    assert request_input[1] == {
        "role": "user",
        "content": [{"type": "input_text", "text": new_goal}],
    }


@pytest.mark.asyncio
async def test_agent_loop_runs_through_native_responses_session() -> None:
    requests: list[dict[str, Any]] = []

    async def handler(socket: ServerConnection) -> None:
        request = json.loads(await socket.recv())
        requests.append(request)
        await socket.send(json.dumps({"type": "response.output_text.delta", "delta": "Complete."}))
        await socket.send(
            json.dumps(
                {
                    "type": "response.completed",
                    "response": {
                        "id": "resp-loop",
                        "status": "completed",
                        "output": [
                            {
                                "type": "message",
                                "role": "assistant",
                                "content": [{"type": "output_text", "text": "Complete."}],
                            }
                        ],
                    },
                }
            )
        )

    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        loop = AgentLoop(
            api_key="test-key",
            base_url=f"http://127.0.0.1:{port}/v1",
            provider="openai",
            client_type="responses_websocket",
            model="gpt-test",
            tools=[],
            system_prompt="Finish the work.",
        )
        events = [event async for event in loop.run([{"role": "user", "content": "Run."}])]

    final = next(event for event in events if event.type == "text_final")
    assert final.data["text"] == "Complete."
    assert requests[0]["instructions"] == "Finish the work."
    assert requests[0]["input"] == [
        {"role": "user", "content": [{"type": "input_text", "text": "Run."}]}
    ]
