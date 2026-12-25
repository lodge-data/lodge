"""The in-flight request ceiling: atomic across processes, self-healing, survives Redis loss."""

from __future__ import annotations

import asyncio
import shutil
import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor

import pytest

from backend.config import settings
from backend.modules.metering.admission import AdmissionRefused
from backend.modules.metering.request_concurrency import ConcurrencyLeases


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@pytest.fixture
def redis_server(monkeypatch, tmp_path):
    binary = shutil.which("redis-server")
    if binary is None:
        pytest.skip("redis-server is not installed")
    port = _free_port()
    process = subprocess.Popen(
        [binary, "--port", str(port), "--save", "", "--dir", str(tmp_path)],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    for _ in range(50):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=0.1).close()
            break
        except OSError:
            time.sleep(0.1)
    url = f"redis://127.0.0.1:{port}/0"
    monkeypatch.setattr(settings, "redis_url", url)
    yield url
    process.terminate()
    process.wait(timeout=10)


async def _try(leases: ConcurrencyLeases, scope: str, limit: int):
    try:
        return await leases.acquire(scope, limit)
    except AdmissionRefused:
        return None


async def test_ceiling_holds_for_simultaneous_requests(redis_server):
    leases = ConcurrencyLeases()

    granted = await asyncio.gather(*[_try(leases, "t1", 50) for _ in range(300)])

    assert sum(lease is not None for lease in granted) == 50


def test_ceiling_holds_across_processes_without_a_lock(redis_server):
    """Eight replicas race for the same ceiling; exactly `limit` are admitted."""

    def replica(_: int) -> int:
        leases = ConcurrencyLeases()

        async def run() -> int:
            results = await asyncio.gather(*[_try(leases, "shared", 60) for _ in range(40)])
            return sum(lease is not None for lease in results)

        return asyncio.run(run())

    with ThreadPoolExecutor(max_workers=8) as pool:
        admitted = sum(pool.map(replica, range(8)))

    assert admitted == 60


async def test_released_slot_is_reusable(redis_server):
    leases = ConcurrencyLeases()
    first = await leases.acquire("t", 1)
    assert await _try(leases, "t", 1) is None

    await leases.release(first)

    assert await _try(leases, "t", 1) is not None


async def test_release_is_idempotent(redis_server):
    leases = ConcurrencyLeases()
    held = await leases.acquire("t", 2)
    other = await leases.acquire("t", 2)

    await leases.release(held)
    await leases.release(held)

    assert await _try(leases, "t", 2) is not None
    assert await _try(leases, "t", 2) is None
    await leases.release(other)


async def test_crashed_process_slots_expire(redis_server):
    """A replica that dies never releases or renews; its slots free themselves."""
    crashed = ConcurrencyLeases(ttl_s=1)
    for _ in range(3):
        await crashed.acquire("t", 3)
    survivor = ConcurrencyLeases()
    assert await _try(survivor, "t", 3) is None

    await asyncio.sleep(1.3)

    assert await _try(survivor, "t", 3) is not None


async def test_live_process_keeps_slots_past_the_ttl(redis_server):
    """A long response stream renews its lease and is not evicted mid-flight."""
    leases = ConcurrencyLeases(ttl_s=1)
    await leases.acquire("t", 1)
    for _ in range(4):
        await asyncio.sleep(0.4)
        await leases.renew()

    assert await _try(ConcurrencyLeases(), "t", 1) is None


async def test_keyspace_is_one_bounded_key_per_scope(redis_server):
    import redis.asyncio as aioredis

    leases = ConcurrencyLeases()
    await asyncio.gather(*[_try(leases, "tenant-a", 20) for _ in range(100)])
    await asyncio.gather(*[_try(leases, "tenant-b", 5) for _ in range(100)])

    client = aioredis.from_url(redis_server)
    keys = sorted([key.decode() async for key in client.scan_iter("lodge:admit:*")])
    assert keys == ["lodge:admit:req:tenant-a", "lodge:admit:req:tenant-b"]
    assert await client.zcard("lodge:admit:req:tenant-a") == 20
    assert await client.zcard("lodge:admit:req:tenant-b") == 5
    assert 0 < await client.pttl("lodge:admit:req:tenant-a") <= 90_000
    await client.aclose()


async def test_redis_loss_degrades_to_a_per_process_ceiling_quickly(monkeypatch):
    monkeypatch.setattr(settings, "redis_url", "redis://127.0.0.1:1/0")
    leases = ConcurrencyLeases()

    started = time.monotonic()
    granted = [await _try(leases, "t", 4) for _ in range(10)]
    elapsed = time.monotonic() - started

    assert sum(lease is not None for lease in granted) == 4
    assert elapsed < 1.0, "an open circuit must not pay a connect attempt per request"
    assert not leases.available
    await leases.release(granted[0])
    assert await _try(leases, "t", 4) is not None


async def test_redis_that_hangs_costs_a_bounded_timeout(monkeypatch):
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(8)
    monkeypatch.setattr(settings, "redis_url", f"redis://127.0.0.1:{listener.getsockname()[1]}/0")
    leases = ConcurrencyLeases()

    started = time.monotonic()
    lease = await leases.acquire("t", 1)
    elapsed = time.monotonic() - started
    listener.close()

    assert lease is not None and not lease.remote
    assert elapsed < 1.0


async def test_redis_returning_mid_flight_resumes_shared_counting(redis_server, monkeypatch):
    leases = ConcurrencyLeases()
    leases._down_until = time.monotonic() + 3600
    local = await leases.acquire("t", 5)
    assert not local.remote

    leases._down_until = 0.0
    remote = await leases.acquire("t", 5)

    assert remote.remote
    await leases.release(local)
    await leases.release(remote)
