"""Capabilities run on the event loop that owns their async clients.

Background agent runs (pipeline agent tasks and agent-backed ontology
operations) create the pgvector store and the embedder on the agent's own
event loop. The model reaches ``search_documents`` through the shell, whose
broker thread used to execute every call in a fresh ``asyncio.run`` loop, so
the loop-bound clients were touched from a foreign loop and the search failed
with "attached to a different event loop".

These tests drive the broker exactly as the scheduled runtime does: through
``_run_async`` (the managed-pipeline bridge), with the store bound to that loop
and the shell's socket client running in a worker thread.
"""

from __future__ import annotations

import asyncio
import json
import socket
import time
import uuid
from pathlib import Path
from typing import Any

import pytest

from backend.core.agent.contracts import AgentInvocationContext, Tool
from backend.core.agent.document_search_tools import SearchDocumentsTool
from backend.core.agent.shell_runtime.broker import CapabilityBroker, capability_socket_path
from backend.core.vectors.base import VectorSearchResult
from backend.modules.managed_pipelines.agent_task_runtime_loop import _run_async


class _LoopBoundClient:
    """Mimics asyncpg/httpx: bound to the first loop that awaits it."""

    def __init__(self) -> None:
        self.loop: asyncio.AbstractEventLoop | None = None

    async def touch(self) -> None:
        loop = asyncio.get_running_loop()
        if self.loop is None:
            self.loop = loop
        elif self.loop is not loop:
            raise RuntimeError("Task got Future attached to a different loop")
        await asyncio.sleep(0)


class _LoopBoundVectors:
    def __init__(self) -> None:
        self.client = _LoopBoundClient()
        self.document_id = str(uuid.uuid4())

    async def ensure_collection(self, name: str, dimension: int) -> None:
        await self.client.touch()

    async def search(self, **_kwargs: Any) -> list[VectorSearchResult]:
        await self.client.touch()
        return [
            VectorSearchResult(
                id="chunk-1",
                score=0.9,
                content="The vendor is Harbor Hardware.",
                metadata={"document_id": self.document_id, "chunk_index": 3},
            )
        ]


class _LoopBoundEmbedder:
    def __init__(self) -> None:
        self.client = _LoopBoundClient()

    async def embed_query(self, query: str) -> list[float]:
        await self.client.touch()
        return [0.0]

    def dimension(self) -> int:
        return 1


def _call(socket_path: Path, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    payload = json.dumps({"action": "call", "name": name, "arguments": arguments}).encode()
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.connect(str(socket_path))
        client.sendall(len(payload).to_bytes(8, "big") + payload)
        size = int.from_bytes(client.recv(8), "big")
        body = b""
        while len(body) < size:
            body += client.recv(size - len(body))
    return json.loads(body)


def _context() -> AgentInvocationContext:
    return AgentInvocationContext(
        conversation_id=None,
        model_id="test-model",
        tool_name="execute_shell",
        tool_call_id="call-1",
        turn_index=0,
        permission_mode="auto",
    )


@pytest.mark.unit
def test_search_documents_through_the_shell_uses_the_agents_loop(monkeypatch) -> None:
    vectors = _LoopBoundVectors()
    embedder = _LoopBoundEmbedder()
    monkeypatch.setattr(
        SearchDocumentsTool, "_document_titles", lambda _self, _ids: {vectors.document_id: "Vendor"}
    )

    async def agent_turn() -> tuple[list[dict[str, Any]], asyncio.AbstractEventLoop]:
        agent_loop = asyncio.get_running_loop()
        # The runtime binds the store to the agent's loop before the run.
        await vectors.client.touch()
        await embedder.client.touch()
        tool = SearchDocumentsTool(embedder, vectors, uuid.uuid4())  # type: ignore[arg-type]
        socket_path = capability_socket_path()
        with CapabilityBroker(socket_path=socket_path, tools=[tool], context=_context()):
            # Two calls: the first foreign loop is also where a pool would
            # otherwise be (re)bound, so the second is the one that broke.
            responses = [
                await asyncio.to_thread(
                    _call, socket_path, "search_documents", {"query": f"vendor {i}"}
                )
                for i in range(2)
            ]
        return responses, agent_loop

    responses, agent_loop = _run_async(agent_turn())

    for response in responses:
        assert response["ok"] is True, response
        assert response["result"]["results"][0]["chunk_index"] == 3
    assert vectors.client.loop is agent_loop
    assert embedder.client.loop is agent_loop


@pytest.mark.unit
def test_broker_without_an_owning_loop_still_executes(monkeypatch) -> None:
    """Synchronous callers (CLI scripts, sync tests) have no loop to return to."""

    vectors = _LoopBoundVectors()
    embedder = _LoopBoundEmbedder()
    monkeypatch.setattr(
        SearchDocumentsTool, "_document_titles", lambda _self, _ids: {vectors.document_id: "Vendor"}
    )
    tool = SearchDocumentsTool(embedder, vectors, uuid.uuid4())  # type: ignore[arg-type]
    socket_path = capability_socket_path()
    with CapabilityBroker(socket_path=socket_path, tools=[tool], context=_context()):
        response = _call(socket_path, "search_documents", {"query": "vendor"})

    assert response["ok"] is True, response


class _SlowTool(Tool):
    """A capability that outlives its shell unless it is cancelled."""

    def __init__(self) -> None:
        self.started = asyncio.Event()
        self.cancelled = asyncio.Event()

    def name(self) -> str:
        return "slow_capability"

    def schema(self) -> dict:
        return {
            "name": self.name(),
            "description": "Wait a long time.",
            "parameters": {"type": "object", "properties": {}},
        }

    async def execute(self, tool_input: dict) -> dict:
        self.started.set()
        try:
            await asyncio.sleep(30)
        except asyncio.CancelledError:
            self.cancelled.set()
            raise
        return {"finished": True}

    def is_read_only(self) -> bool:
        return True


@pytest.mark.unit
def test_closing_the_broker_cancels_a_running_capability_without_stalling_the_loop() -> None:
    """The shell timed out or was cancelled while a capability was running."""

    async def agent_turn() -> tuple[float, dict[str, Any], bool]:
        tool = _SlowTool()
        socket_path = capability_socket_path()
        async with CapabilityBroker(socket_path=socket_path, tools=[tool], context=_context()):
            client = asyncio.create_task(
                asyncio.to_thread(_call, socket_path, "slow_capability", {})
            )
            await asyncio.wait_for(tool.started.wait(), timeout=5)
            closing = time.monotonic()
        closed_after = time.monotonic() - closing
        response = await asyncio.wait_for(client, timeout=5)
        return closed_after, response, tool.cancelled.is_set()

    closed_after, response, cancelled = _run_async(agent_turn())

    assert cancelled is True
    assert closed_after < 2
    assert response["ok"] is False


@pytest.mark.unit
def test_a_capability_past_the_shell_deadline_is_cancelled() -> None:
    async def agent_turn() -> tuple[dict[str, Any], bool]:
        tool = _SlowTool()
        socket_path = capability_socket_path()
        async with CapabilityBroker(
            socket_path=socket_path,
            tools=[tool],
            context=_context(),
            call_timeout_seconds=0.2,
        ):
            response = await asyncio.to_thread(_call, socket_path, "slow_capability", {})
            await asyncio.wait_for(tool.cancelled.wait(), timeout=5)
        return response, tool.cancelled.is_set()

    response, cancelled = _run_async(agent_turn())

    assert response["ok"] is False
    assert "shell deadline" in response["error"]
    assert cancelled is True
