from __future__ import annotations

import asyncio

import pytest
from fastapi import HTTPException

from backend.api.network.graph import _await_graph_work
from backend.api.network.graph_build import GraphRequestCancelled


class _Request:
    def __init__(self, disconnected: bool) -> None:
        self.disconnected = disconnected
        self.checks = 0

    async def is_disconnected(self) -> bool:
        self.checks += 1
        return self.disconnected


class _QueryControl:
    def __init__(self) -> None:
        self.cancelled = 0
        self.released = 0

    def cancel(self) -> None:
        self.cancelled += 1

    def release(self) -> None:
        self.released += 1


@pytest.mark.asyncio
async def test_completed_graph_work_wins_over_a_late_disconnect() -> None:
    request = _Request(disconnected=True)
    control = _QueryControl()

    async def complete():
        return {"nodes": []}, []

    result = await _await_graph_work(request, asyncio.create_task(complete()), control)

    assert result == ({"nodes": []}, [])
    assert request.checks == 0
    assert control.cancelled == 0
    assert control.released == 1


@pytest.mark.asyncio
async def test_disconnected_client_cancels_database_work() -> None:
    request = _Request(disconnected=True)
    control = _QueryControl()

    async def abandoned_work():
        await asyncio.sleep(0.2)
        raise GraphRequestCancelled

    with pytest.raises(HTTPException) as raised:
        await _await_graph_work(
            request,
            asyncio.create_task(abandoned_work()),
            control,
        )

    assert raised.value.status_code == 499
    assert control.cancelled == 1
    assert control.released == 1


@pytest.mark.asyncio
async def test_server_task_cancellation_also_cancels_database_work() -> None:
    request = _Request(disconnected=False)
    control = _QueryControl()
    work = asyncio.create_task(asyncio.sleep(10))
    waiting = asyncio.create_task(_await_graph_work(request, work, control))
    await asyncio.sleep(0)

    waiting.cancel()
    with pytest.raises(asyncio.CancelledError):
        await waiting
    work.cancel()

    assert control.cancelled == 1
    assert control.released == 1
