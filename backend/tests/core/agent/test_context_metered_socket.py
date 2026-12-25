"""Benchmarks must exercise the same receive path as production sessions."""

import asyncio
import json

import pytest
from websockets.asyncio.server import ServerConnection, serve

from backend.core.agent.evals.context_benchmark import NativeResponsesTransport


@pytest.mark.asyncio
async def test_metered_transport_receives_real_socket_events_and_preserves_trace() -> None:
    async def handler(socket: ServerConnection) -> None:
        async for raw in socket:
            request = json.loads(raw)
            assert request["type"] == "response.create"
            for event in [
                {
                    "type": "response.output_item.added",
                    "output_index": 0,
                    "item": {
                        "type": "function_call",
                        "call_id": "call-traced",
                        "name": "read_record",
                        "arguments": "",
                    },
                },
                {
                    "type": "response.function_call_arguments.delta",
                    "output_index": 0,
                    "delta": '{"id":"record"}',
                },
                {"type": "response.completed", "response": {"id": "resp-done", "output": []}},
            ]:
                await socket.send(json.dumps(event))

    async with serve(handler, "127.0.0.1", 0) as server:
        transport = NativeResponsesTransport(
            api_key="fixture",
            base_url=f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}/v1",
            provider="openai",
            model="gpt-test",
            instructions="Work.",
            prompt_cache_key="metered-receive",
            compact_threshold=100000,
            supports_reasoning=True,
        )
        try:
            stream = await transport.create_stream(
                messages=[{"role": "user", "content": "Read."}], tools=[], max_output_tokens=100
            )
            async with asyncio.timeout(2):
                chunks = [chunk async for chunk in stream]
            assert chunks[0].choices[0].delta.tool_calls[0].id == "call-traced"
            assert transport.last_outbound_bytes > 0
            assert transport.full_context_turns == 1
            assert transport.used_previous_response_turns == 0
            assert transport.completed_provider_calls() == (
                {
                    "output_index": 0,
                    "call_id": "call-traced",
                    "name": "read_record",
                    "arguments": '{"id":"record"}',
                },
            )
        finally:
            await transport.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("read_mode", ["receive", "iterate"])
async def test_metered_socket_keeps_both_interfaces_and_exact_accounting(read_mode: str) -> None:
    from types import SimpleNamespace

    from websockets.asyncio.client import connect

    from backend.core.agent.evals.context_provider_trace import MeteredSocket

    observed = []
    raw_event = json.dumps(
        {"type": "response.output_text.delta", "delta": "é" * 2000}, ensure_ascii=False
    )

    async def handler(socket: ServerConnection) -> None:
        await socket.recv()
        await socket.send(raw_event)

    owner = SimpleNamespace(
        last_outbound_bytes=0,
        used_previous_response_turns=0,
        full_context_turns=0,
        observe_provider_event=observed.append,
    )
    async with serve(handler, "127.0.0.1", 0) as server:
        async with connect(f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}") as socket:
            metered = MeteredSocket(socket, owner)
            payload = {"type": "response.create", "input": "é"}
            if read_mode == "iterate":
                payload["previous_response_id"] = "resp-previous"
            request = json.dumps(payload, ensure_ascii=False)
            await metered.send(request)
            event = await asyncio.wait_for(
                metered.recv() if read_mode == "receive" else anext(aiter(metered)), 2
            )
            assert event == raw_event
            assert observed == [raw_event]
            assert owner.last_outbound_bytes == len(request.encode())
            assert owner.full_context_turns == (read_mode == "receive")
            assert owner.used_previous_response_turns == (read_mode == "iterate")
            await metered.close()
