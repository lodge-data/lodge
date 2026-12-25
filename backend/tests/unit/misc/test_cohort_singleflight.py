"""Cold cohort requests share work only after each caller is authorized again."""

import asyncio
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Barrier, Event, Lock

import pytest
from fastapi import HTTPException, Response

from backend.api.ontology import cohort_singleflight as flight
from backend.api.ontology.read_cache import ReadCacheLookup
from backend.modules.ontology.timeseries.summary_projection_wait import (
    wait_for_cold_summary_projection,
)


def run(route, *args, **kwargs):
    return asyncio.run(route(*args, **kwargs))


def _lookup(fence="r1", *, cacheable=True):
    return ReadCacheLookup(surface="cohort", cacheable=cacheable, identity="shape", fence=fence)


def _result(value):
    return {"items": [{"value": value}], "summary_projection": {"fresh": True, "revision": "r1"}}


def test_cold_read_is_computed_once_and_waiters_are_reauthorized(monkeypatch):
    started, release, all_waiting = Event(), Event(), Event()
    lock = Lock()
    waiting = 0
    checks = []
    records = []
    computes = []

    class TrackingFuture(Future):
        def add_done_callback(self, callback):
            nonlocal waiting
            with lock:
                waiting += 1
                if waiting == 7:
                    all_waiting.set()
            return super().add_done_callback(callback)

    monkeypatch.setattr(flight, "Future", TrackingFuture)

    @flight.wait_for_coalesced_cohort
    @wait_for_cold_summary_projection
    def route():
        checks.append(True)

        def compute():
            computes.append(True)
            started.set()
            assert release.wait(3)
            records.append(True)
            return _result("visible")

        return flight.serve_coalesced_cohort(
            _lookup(), record=lambda *_: records.append(True), compute=compute
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        leader = pool.submit(run, route)
        assert started.wait(2)
        followers = [pool.submit(run, route) for _ in range(7)]
        assert all_waiting.wait(2)
        release.set()
        responses = [leader.result(), *(future.result() for future in followers)]
    assert len(computes) == 1 and len(checks) == 15 and len(records) == 8
    assert all(
        isinstance(response, Response) and response.body == responses[0].body
        for response in responses
    )
    assert sum(response.background is not None for response in responses) == 1
    assert not flight._flights


def test_different_fences_are_computed_independently():
    both_started = Barrier(2)

    @flight.wait_for_coalesced_cohort
    @wait_for_cold_summary_projection
    def route(fence):
        def compute():
            both_started.wait(timeout=2)
            return _result(fence)

        return flight.serve_coalesced_cohort(
            _lookup(fence), record=lambda *_: None, compute=compute
        )

    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(run, route, "r1")
        second = pool.submit(run, route, "r2")
        assert b'"r1"' in first.result().body
        assert b'"r2"' in second.result().body


def test_waiter_does_not_reuse_a_response_after_its_policy_changes(monkeypatch):
    started, release, waiting, revoked = Event(), Event(), Event(), Event()

    class TrackingFuture(Future):
        def add_done_callback(self, callback):
            waiting.set()
            return super().add_done_callback(callback)

    monkeypatch.setattr(flight, "Future", TrackingFuture)

    @flight.wait_for_coalesced_cohort
    @wait_for_cold_summary_projection
    def route(reader):
        allowed = reader != "viewer" or not revoked.is_set()
        lookup = _lookup("r1" if allowed else "r2", cacheable=allowed)

        def compute():
            if reader == "owner":
                started.set()
                assert release.wait(3)
                return _result("private")
            return _result("redacted")

        return flight.serve_coalesced_cohort(lookup, record=lambda *_: None, compute=compute)

    with ThreadPoolExecutor(max_workers=2) as pool:
        leader = pool.submit(run, route, "owner")
        assert started.wait(2)
        viewer = pool.submit(run, route, "viewer")
        assert waiting.wait(2)
        revoked.set()
        release.set()
        assert b'"private"' in leader.result().body
        assert viewer.result()["items"] == [{"value": "redacted"}]


def test_wait_is_bounded_and_a_failed_fill_does_not_strand_the_key(monkeypatch):
    started, release = Event(), Event()
    monkeypatch.setattr(flight, "_WAIT_SECONDS", 0.01)

    @flight.wait_for_coalesced_cohort
    @wait_for_cold_summary_projection
    def route(fail=False):
        def compute():
            if fail:
                raise ValueError("failed")
            started.set()
            assert release.wait(2)
            return _result("done")

        return flight.serve_coalesced_cohort(_lookup(), record=lambda *_: None, compute=compute)

    with pytest.raises(ValueError):
        run(route, fail=True)
    assert not flight._flights
    with ThreadPoolExecutor(max_workers=1) as pool:
        leader = pool.submit(run, route)
        assert started.wait(2)
        try:
            with pytest.raises(HTTPException) as refused:
                run(route)
            assert refused.value.status_code == 503
        finally:
            release.set()
        assert b'"done"' in leader.result().body
    assert not flight._flights


def test_many_cohort_waiters_leave_request_threads_available(monkeypatch):
    from anyio.to_thread import run_sync

    started, release, all_waiting = Event(), Event(), Event()
    lock = Lock()
    waiting = 0
    computes = []

    class TrackingFuture(Future):
        def add_done_callback(self, callback):
            nonlocal waiting
            with lock:
                waiting += 1
                if waiting == 40:
                    all_waiting.set()
            return super().add_done_callback(callback)

    monkeypatch.setattr(flight, "Future", TrackingFuture)

    @flight.wait_for_coalesced_cohort
    @wait_for_cold_summary_projection
    def route():
        def compute():
            computes.append(True)
            started.set()
            assert release.wait(8)
            return _result("shared")

        return flight.serve_coalesced_cohort(_lookup(), record=lambda *_: None, compute=compute)

    async def exercise():
        leader = asyncio.create_task(route())
        assert await asyncio.to_thread(started.wait, 3)
        followers = [asyncio.create_task(route()) for _ in range(40)]
        try:
            assert await asyncio.to_thread(all_waiting.wait, 5)
            assert all(not task.done() for task in followers)
            assert await asyncio.wait_for(run_sync(lambda: True), timeout=1)
            followers[0].cancel()
            with pytest.raises(asyncio.CancelledError):
                await followers[0]
        finally:
            release.set()
        responses = await asyncio.gather(leader, *followers[1:])
        assert all(isinstance(response, Response) for response in responses)
        assert all(response.body == responses[0].body for response in responses)

    asyncio.run(exercise())
    assert len(computes) == 1
    assert not flight._flights


def test_shared_cohort_wait_respects_outer_request_budget(monkeypatch):
    import time

    from backend.core.db.statement_budget import statement_budget

    started, release = Event(), Event()
    monkeypatch.setattr(flight, "_WAIT_SECONDS", 5)

    @flight.wait_for_coalesced_cohort
    @wait_for_cold_summary_projection
    def route():
        def compute():
            started.set()
            assert release.wait(3)
            return _result("done")

        return flight.serve_coalesced_cohort(_lookup(), record=lambda *_: None, compute=compute)

    async def exercise():
        leader = asyncio.create_task(route())
        assert await asyncio.to_thread(started.wait, 2)
        try:
            with statement_budget(statement_ms=1000, total_seconds=0.08):
                start = time.monotonic()
                with pytest.raises(HTTPException) as refused:
                    await route()
                assert refused.value.status_code == 503
                assert time.monotonic() - start < 0.8
        finally:
            release.set()
        assert isinstance(await leader, Response)

    asyncio.run(exercise())


def test_http_cohort_followers_do_not_starve_unrelated_requests(monkeypatch):
    import time

    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from backend.api.ontology.read_budget import gateway_read_budget

    started, release, all_waiting = Event(), Event(), Event()
    lock = Lock()
    waiting = 0

    class TrackingFuture(Future):
        def add_done_callback(self, callback):
            nonlocal waiting
            with lock:
                waiting += 1
                if waiting == 40:
                    all_waiting.set()
            return super().add_done_callback(callback)

    monkeypatch.setattr(flight, "Future", TrackingFuture)
    app = FastAPI()

    @app.get("/summary")
    @gateway_read_budget
    @flight.wait_for_coalesced_cohort
    @wait_for_cold_summary_projection
    def summary():
        def compute():
            started.set()
            assert release.wait(8)
            return _result("shared")

        return flight.serve_coalesced_cohort(_lookup(), record=lambda *_: None, compute=compute)

    @app.get("/ping")
    def ping():
        return {"ok": True}

    with TestClient(app) as client, ThreadPoolExecutor(max_workers=41) as pool:
        leader = pool.submit(client.get, "/summary")
        assert started.wait(3)
        followers = [pool.submit(client.get, "/summary") for _ in range(40)]
        try:
            assert all_waiting.wait(5)
            start = time.monotonic()
            assert client.get("/ping").json() == {"ok": True}
            assert time.monotonic() - start < 1
        finally:
            release.set()
        responses = [leader.result(timeout=5), *(future.result(timeout=5) for future in followers)]
    assert all(
        response.status_code == 200 and response.content == responses[0].content
        for response in responses
    )


def test_shared_cohort_waiter_limit_fails_closed():
    started, release = Event(), Event()
    held = [flight._COHORT_WAITERS.acquire(blocking=False) for _ in range(256)]
    assert all(held)

    @flight.wait_for_coalesced_cohort
    @wait_for_cold_summary_projection
    def route():
        def compute():
            started.set()
            assert release.wait(3)
            return _result("done")

        return flight.serve_coalesced_cohort(_lookup(), record=lambda *_: None, compute=compute)

    async def exercise():
        leader = asyncio.create_task(route())
        assert await asyncio.to_thread(started.wait, 2)
        try:
            with pytest.raises(HTTPException) as refused:
                await route()
            assert refused.value.status_code == 503
        finally:
            release.set()
        assert isinstance(await leader, Response)

    try:
        asyncio.run(exercise())
    finally:
        for _ in held:
            flight._COHORT_WAITERS.release()
