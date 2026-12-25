"""An API replica near its memory limit serves fewer requests instead of dying."""

from __future__ import annotations

import asyncio
from pathlib import Path

import httpx
import pytest
from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from backend.core.middleware.memory_pressure import (
    PRESSURE_CONCURRENCY,
    MemoryPressureMiddleware,
    MemoryReading,
    read_cgroup_memory,
)

LIMIT = 2 * 1024**3
CALM = MemoryReading(working_set=LIMIT // 4, limit=LIMIT)
PRESSED = MemoryReading(working_set=int(LIMIT * 0.9), limit=LIMIT)


class Gate:
    """Holds slow requests in flight until the test lets them finish."""

    def __init__(self) -> None:
        self.release = asyncio.Event()
        self.entered = 0


def _app(gate: Gate, reading: list[MemoryReading | None]) -> MemoryPressureMiddleware:
    async def slow(_request: Request) -> JSONResponse:
        gate.entered += 1
        await gate.release.wait()
        return JSONResponse({"ok": True})

    async def fast(_request: Request) -> JSONResponse:
        return JSONResponse({"ok": True})

    inner = Starlette(
        routes=[
            Route("/api/slow", slow),
            Route("/api/fast", fast),
            Route("/healthz/ready", fast),
        ]
    )
    # A clock that always moves past the sampling interval reads every request.
    ticks = iter(range(0, 10_000))
    return MemoryPressureMiddleware(
        inner, reader=lambda: reading[0], clock=lambda: float(next(ticks))
    )


def _client(app: MemoryPressureMiddleware) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


async def _fill_slots(client: httpx.AsyncClient, gate: Gate) -> list[asyncio.Task]:
    held = [asyncio.create_task(client.get("/api/slow")) for _ in range(PRESSURE_CONCURRENCY)]
    while gate.entered < PRESSURE_CONCURRENCY:
        await asyncio.sleep(0)
    return held


@pytest.mark.asyncio
@pytest.mark.parametrize("reading", [CALM, None], ids=["below-the-line", "no-memory-limit"])
async def test_without_pressure_nothing_is_limited(reading: MemoryReading | None) -> None:
    gate = Gate()
    async with _client(_app(gate, [reading])) as client:
        held = [
            asyncio.create_task(client.get("/api/slow")) for _ in range(PRESSURE_CONCURRENCY + 3)
        ]
        while gate.entered < PRESSURE_CONCURRENCY + 3:
            await asyncio.sleep(0)
        assert (await client.get("/api/fast")).status_code == 200
        gate.release.set()
        assert all(r.status_code == 200 for r in await asyncio.gather(*held))


@pytest.mark.asyncio
async def test_under_pressure_a_request_past_the_reduced_concurrency_is_refused() -> None:
    gate, reading = Gate(), [PRESSED]
    async with _client(_app(gate, reading)) as client:
        held = await _fill_slots(client, gate)
        refused = await client.get("/api/fast")
        assert refused.status_code == 503
        assert refused.headers["retry-after"] == "2"
        gate.release.set()
        assert all(r.status_code == 200 for r in await asyncio.gather(*held))
        # The replica keeps serving at the reduced concurrency.
        assert (await client.get("/api/fast")).status_code == 200


@pytest.mark.asyncio
async def test_health_checks_are_never_refused() -> None:
    gate, reading = Gate(), [PRESSED]
    async with _client(_app(gate, reading)) as client:
        held = await _fill_slots(client, gate)
        assert (await client.get("/healthz/ready")).status_code == 200
        gate.release.set()
        await asyncio.gather(*held)


@pytest.mark.asyncio
async def test_an_open_event_stream_does_not_hold_a_slot() -> None:
    """Driven at the ASGI level: an HTTP test client buffers a stream to its end."""

    finish = asyncio.Event()
    headers_sent = 0
    all_started = asyncio.Event()

    async def inner(scope, receive, send) -> None:
        content_type = b"text/event-stream" if scope["path"] == "/api/stream" else b"text/plain"
        await send(
            {
                "type": "http.response.start",
                "status": 200,
                "headers": [(b"content-type", content_type)],
            }
        )
        if scope["path"] == "/api/stream":
            nonlocal headers_sent
            headers_sent += 1
            if headers_sent == PRESSURE_CONCURRENCY:
                all_started.set()
            await finish.wait()
        await send({"type": "http.response.body", "body": b""})

    middleware = MemoryPressureMiddleware(inner, reader=lambda: PRESSED)

    async def call(path: str) -> int:
        statuses: list[int] = []

        async def receive():
            return {"type": "http.request", "body": b"", "more_body": False}

        async def send(message) -> None:
            if message["type"] == "http.response.start":
                statuses.append(message["status"])

        await middleware(
            {"type": "http", "path": path, "method": "GET", "headers": []}, receive, send
        )
        return statuses[0]

    streams = [asyncio.create_task(call("/api/stream")) for _ in range(PRESSURE_CONCURRENCY)]
    await all_started.wait()
    # Every open stream already gave its slot back.
    assert await call("/api/fast") == 200
    finish.set()
    assert await asyncio.gather(*streams) == [200] * PRESSURE_CONCURRENCY


def _cgroup(tmp_path: Path, *, limit: str, current: int, inactive_file: int) -> Path:
    (tmp_path / "memory.max").write_text(f"{limit}\n")
    (tmp_path / "memory.current").write_text(f"{current}\n")
    (tmp_path / "memory.stat").write_text(
        f"anon {current}\nfile 0\ninactive_file {inactive_file}\nactive_file 0\n"
    )
    return tmp_path


def test_near_the_limit_the_working_set_leaves_out_reclaimable_file_cache(
    tmp_path: Path,
) -> None:
    current = int(LIMIT * 0.9)
    root = _cgroup(tmp_path, limit=str(LIMIT), current=current, inactive_file=300)
    assert read_cgroup_memory(root) == MemoryReading(working_set=current - 300, limit=LIMIT)


def test_well_below_the_limit_the_total_charge_is_enough(tmp_path: Path) -> None:
    root = _cgroup(tmp_path, limit=str(LIMIT), current=1_000, inactive_file=300)
    (root / "memory.stat").unlink()
    assert read_cgroup_memory(root) == MemoryReading(working_set=1_000, limit=LIMIT)


def test_an_unlimited_or_unreadable_cgroup_reads_as_no_limit(tmp_path: Path) -> None:
    assert read_cgroup_memory(_cgroup(tmp_path, limit="max", current=1, inactive_file=0)) is None
    assert read_cgroup_memory(tmp_path / "missing") is None
