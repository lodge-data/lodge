"""Native Codex compaction must not outlive a silent transport indefinitely."""

import asyncio
import json

import pytest
from websockets.asyncio.client import connect
from websockets.asyncio.server import ServerConnection, serve

from backend.core.agent.loop import responses_compaction, responses_socket
from backend.core.agent.loop.responses_compaction import ResponsesCompactionError, compact_on_socket


@pytest.mark.asyncio
@pytest.mark.parametrize("mode", ["silent", "closed", "active", "cancelled"])
async def test_native_compaction_receive_lifecycle(
    monkeypatch: pytest.MonkeyPatch, mode: str
) -> None:
    received = asyncio.Event()

    async def read(socket):
        return await responses_socket.next_event(socket, idle_timeout=0.05)

    monkeypatch.setattr(responses_compaction, "next_event", read)

    async def handler(socket: ServerConnection) -> None:
        await socket.recv()
        received.set()
        if mode == "closed":
            await socket.close()
        elif mode == "active":
            for _ in range(5):
                await socket.send(json.dumps({"type": "response.in_progress"}))
                await asyncio.sleep(0.02)
            await socket.send(
                json.dumps(
                    {
                        "type": "response.completed",
                        "response": {
                            "id": "resp-compact",
                            "output": [{"type": "compaction", "encrypted_content": "opaque"}],
                        },
                    }
                )
            )
        await socket.wait_closed()

    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        async with connect(f"ws://127.0.0.1:{port}") as socket:
            task = asyncio.create_task(
                compact_on_socket(
                    socket,
                    {
                        "type": "response.create",
                        "input": [{"role": "user", "content": "Keep my request."}],
                    },
                )
            )
            await asyncio.wait_for(received.wait(), 2)
            if mode in {"silent", "closed"}:
                with pytest.raises(ResponsesCompactionError, match="stalled or closed") as exc:
                    await asyncio.wait_for(task, 1)
                assert isinstance(
                    exc.value.__cause__,
                    (
                        responses_socket.ResponsesStreamStalled,
                        responses_compaction.ConnectionClosed,
                    ),
                )
            elif mode == "cancelled":
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task
            else:
                result = await asyncio.wait_for(task, 2)
                assert result.output == [
                    {"role": "user", "content": "Keep my request."},
                    {"type": "compaction", "encrypted_content": "opaque"},
                ]
