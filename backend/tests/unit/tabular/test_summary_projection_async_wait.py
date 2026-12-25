"""Cold projection waits release request threads and respect their budgets."""

import asyncio
import threading
import time

import anyio.to_thread
import pytest
from fastapi import HTTPException

from backend.api.ontology.read_budget import gateway_read_budget
from backend.config import settings
from backend.core.db.statement_budget import (
    StatementBudgetExceeded,
    remaining_budget_seconds,
    statement_budget,
)
from backend.modules.ontology.timeseries import summary_projection_wait as wait


def test_many_cold_waiters_leave_worker_threads_available(monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_cold_wait_seconds", 5)
    monkeypatch.setattr(wait, "_POLL_SECONDS", 0.02)
    finished = threading.Event()
    seen = threading.Event()
    guard = threading.Lock()
    running = 0
    peak = 0

    def probe(_context):
        nonlocal running, peak
        with guard:
            running += 1
            peak = max(peak, running)
            seen.set()
        try:
            time.sleep(0.03)
            return finished.is_set()
        finally:
            with guard:
                running -= 1

    monkeypatch.setattr(wait, "has_servable_projection", probe)
    monkeypatch.setattr(wait, "_snapshot_exists", lambda _context: False)

    async def exercise():
        tasks = [asyncio.create_task(wait.wait_for_summary_projection(object())) for _ in range(40)]
        assert await asyncio.to_thread(seen.wait, 2)
        assert await asyncio.wait_for(anyio.to_thread.run_sync(lambda: True), timeout=1)
        assert all(not task.done() for task in tasks)
        finished.set()
        assert all(await asyncio.gather(*tasks))

    asyncio.run(exercise())
    # The individual probes are short; none of the 40 waits parks a worker thread.
    assert peak <= 8


def test_wait_does_not_outlive_outer_database_budget(monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_cold_wait_seconds", 10)
    monkeypatch.setattr(wait, "_POLL_SECONDS", 0.02)
    release = threading.Event()

    def slow_probe(*_args):
        release.wait(2)
        return False

    monkeypatch.setattr(wait, "_probe", slow_probe)

    async def exercise():
        with statement_budget(statement_ms=1000, total_seconds=0.08):
            started = time.monotonic()
            try:
                assert await wait.wait_for_summary_projection(object()) is False
                assert time.monotonic() - started < 0.8
            finally:
                release.set()

    asyncio.run(exercise())


def test_gateway_budget_stays_active_for_async_route():
    @gateway_read_budget
    async def route():
        await asyncio.sleep(0)
        assert remaining_budget_seconds() is not None
        raise StatementBudgetExceeded("expired")

    with pytest.raises(HTTPException) as refused:
        asyncio.run(route())
    assert refused.value.status_code == 503


def test_cancellation_keeps_a_running_probe_inside_the_probe_limit(monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_cold_wait_seconds", 5)
    started, release, finished = threading.Event(), threading.Event(), threading.Event()

    def slow_probe(_context):
        started.set()
        try:
            assert release.wait(3)
            return False
        finally:
            finished.set()

    monkeypatch.setattr(wait, "has_servable_projection", slow_probe)
    held = [wait._PROBE_SLOTS.acquire(blocking=False) for _ in range(7)]
    assert all(held)

    async def exercise():
        task = asyncio.create_task(wait.wait_for_summary_projection(object()))
        try:
            assert await asyncio.to_thread(started.wait, 2)
            task.cancel()
            await asyncio.sleep(0.02)
            assert not wait._PROBE_SLOTS.acquire(blocking=False)
        finally:
            release.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await asyncio.to_thread(finished.wait, 2)

    try:
        asyncio.run(exercise())
    finally:
        release.set()
        for acquired in held:
            if acquired:
                wait._PROBE_SLOTS.release()


def test_http_cold_waiters_do_not_starve_unrelated_sync_requests(monkeypatch):
    from concurrent.futures import ThreadPoolExecutor

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    monkeypatch.setattr(settings, "ontology_summary_cold_wait_seconds", 5)
    monkeypatch.setattr(wait, "_POLL_SECONDS", 0.02)
    ready, all_started = threading.Event(), threading.Event()
    lock = threading.Lock()
    started = 0

    def probe(_context, _check_snapshot):
        return ready.is_set()

    monkeypatch.setattr(wait, "_probe", probe)
    app = FastAPI()

    @app.get("/summary")
    @gateway_read_budget
    @wait.wait_for_cold_summary_projection
    def summary():
        nonlocal started
        if not ready.is_set():
            with lock:
                started += 1
                if started == 40:
                    all_started.set()
            raise wait.SummaryProjectionCold(object())
        return {"ready": True}

    @app.get("/ping")
    def ping():
        return {"ok": True}

    with TestClient(app) as client, ThreadPoolExecutor(max_workers=40) as pool:
        requests = [pool.submit(client.get, "/summary") for _ in range(40)]
        try:
            assert all_started.wait(5)
            assert all(not request.done() for request in requests)
            started_at = time.monotonic()
            assert client.get("/ping").json() == {"ok": True}
            assert time.monotonic() - started_at < 1
        finally:
            ready.set()
        assert all(request.result(timeout=5).status_code == 200 for request in requests)


def test_wait_preserves_tenant_admitted_by_the_initial_route(monkeypatch):
    import uuid

    from backend.core.middleware.tenant_context import (
        get_tenant_id,
        set_current_tenant_id,
        tenant_scope,
    )

    tenant = uuid.uuid4()
    calls = 0
    observed = []

    async def ready(_context):
        observed.append(get_tenant_id())
        return True

    monkeypatch.setattr(wait, "wait_for_summary_projection", ready)

    @wait.wait_for_cold_summary_projection
    def route():
        nonlocal calls
        calls += 1
        if calls == 1:
            set_current_tenant_id(tenant)
            raise wait.SummaryProjectionCold(object())
        observed.append(get_tenant_id())
        return "ready"

    async def exercise():
        with tenant_scope(None):
            assert await route() == "ready"
            assert get_tenant_id() is None

    asyncio.run(exercise())
    assert observed == [tenant, tenant]


def test_every_waiter_gets_a_turn_to_probe_a_ready_projection(monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_cold_wait_seconds", 3)
    seen = set()
    guard = threading.Lock()

    def ready(context):
        time.sleep(0.01)
        with guard:
            seen.add(context)
        return True

    monkeypatch.setattr(wait, "has_servable_projection", ready)

    async def exercise():
        results = await asyncio.gather(
            *(wait.wait_for_summary_projection(index) for index in range(64))
        )
        assert all(results)

    asyncio.run(exercise())
    assert seen == set(range(64))


def test_probe_queue_limits_simultaneous_work(monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_cold_wait_seconds", 3)
    guard = threading.Lock()
    running = 0
    peak = 0

    def probe(_context, _check_snapshot):
        nonlocal running, peak
        with guard:
            running += 1
            peak = max(peak, running)
        try:
            time.sleep(0.03)
            return True
        finally:
            with guard:
                running -= 1

    monkeypatch.setattr(wait, "_probe", probe)

    async def exercise():
        assert all(await asyncio.gather(*(wait.wait_for_summary_projection(i) for i in range(40))))

    asyncio.run(exercise())
    assert peak <= 8


def test_wait_deadline_includes_time_queued_for_a_probe(monkeypatch):
    monkeypatch.setattr(settings, "ontology_summary_cold_wait_seconds", 10)
    monkeypatch.setattr(wait, "_probe", lambda *_args: pytest.fail("probe should remain queued"))

    async def exercise():
        gate = wait._probe_gate()
        for _ in range(8):
            await gate.acquire()
        try:
            with statement_budget(statement_ms=1000, total_seconds=0.08):
                started = time.monotonic()
                assert await wait.wait_for_summary_projection(object()) is False
                assert time.monotonic() - started < 0.8
        finally:
            for _ in range(8):
                gate.release()

    asyncio.run(exercise())
