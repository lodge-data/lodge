"""A waiting page reader must not receive a response from an old fence."""

import asyncio
from concurrent.futures import Future
from threading import BoundedSemaphore, Event, Lock

import pytest
from fastapi import HTTPException, Response

from backend.api.ontology import cohort_singleflight as flight
from backend.api.ontology.read_cache import ReadCacheLookup
from backend.core.db import statement_budget as budget_module


def test_waiter_recomputes_if_the_page_fence_changes(monkeypatch):
    started, waiting, release, changed = Event(), Event(), Event(), Event()
    computes = []

    class TrackingFuture(Future):
        def add_done_callback(self, callback):
            waiting.set()
            return super().add_done_callback(callback)

    monkeypatch.setattr(flight, "Future", TrackingFuture)

    @flight.wait_for_coalesced_page
    def page(reader):
        fence = "new" if reader == "viewer" and changed.is_set() else "old"
        lookup = ReadCacheLookup(surface="page", cacheable=True, identity="same", fence=fence)

        def produce():
            computes.append(fence)
            if reader == "owner":
                started.set()
                assert release.wait(3)
            return Response(content=fence), ("page", {})

        return flight.serve_coalesced_read(lookup, record=lambda *_: None, produce=produce)

    async def exercise():
        leader = asyncio.create_task(page("owner"))
        assert await asyncio.to_thread(started.wait, 2)
        viewer = asyncio.create_task(page("viewer"))
        try:
            assert await asyncio.to_thread(waiting.wait, 2)
            changed.set()
        finally:
            release.set()
        assert (await leader).body == b"old"
        assert (await viewer).body == b"new"

    asyncio.run(exercise())
    assert computes == ["old", "new"]


def test_many_waiting_pages_do_not_hold_worker_threads(monkeypatch):
    started, release, all_waiting = Event(), Event(), Event()
    lock = Lock()
    counts = {"waiting": 0, "computed": 0, "checked": 0}
    followers = 64

    class TrackingFuture(Future):
        def add_done_callback(self, callback):
            with lock:
                counts["waiting"] += 1
                if counts["waiting"] == followers:
                    all_waiting.set()
            return super().add_done_callback(callback)

    monkeypatch.setattr(flight, "Future", TrackingFuture)

    @flight.wait_for_coalesced_page
    def page():
        with lock:
            counts["checked"] += 1
        lookup = ReadCacheLookup(surface="page", cacheable=True, identity="same", fence="v1")

        def produce():
            with lock:
                counts["computed"] += 1
            started.set()
            assert release.wait(10)
            return Response(content=b"page"), ("page", {})

        return flight.serve_coalesced_read(lookup, record=lambda *_: None, produce=produce)

    async def exercise():
        leader = asyncio.create_task(page())
        assert await asyncio.to_thread(started.wait, 3)
        waiters = [asyncio.create_task(page()) for _ in range(followers)]
        try:
            # The default AnyIO pool has fewer than 64 threads. All readers can
            # still register while the leader holds one worker thread.
            assert await asyncio.to_thread(all_waiting.wait, 5)
        finally:
            release.set()
        responses = await asyncio.gather(leader, *waiters)
        assert all(response.body == b"page" for response in responses)

    asyncio.run(exercise())
    assert counts == {"waiting": followers, "computed": 1, "checked": 1 + 2 * followers}


@pytest.mark.parametrize("cancel", [False, True])
def test_timed_out_or_canceled_waiter_does_not_cancel_the_shared_fill(monkeypatch, cancel):
    started, waiting, release = Event(), Event(), Event()

    class TrackingFuture(Future):
        def add_done_callback(self, callback):
            waiting.set()
            return super().add_done_callback(callback)

    monkeypatch.setattr(flight, "Future", TrackingFuture)
    monkeypatch.setattr(flight, "_WAIT_SECONDS", 0.05)

    @flight.wait_for_coalesced_page
    def page():
        lookup = ReadCacheLookup(surface="page", cacheable=True, identity="same", fence="v1")

        def produce():
            started.set()
            assert release.wait(3)
            return Response(content=b"page"), ("page", {})

        return flight.serve_coalesced_read(lookup, record=lambda *_: None, produce=produce)

    async def exercise():
        leader = asyncio.create_task(page())
        assert await asyncio.to_thread(started.wait, 2)
        waiter = asyncio.create_task(page())
        try:
            assert await asyncio.to_thread(waiting.wait, 2)
            if cancel:
                waiter.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await waiter
            else:
                with pytest.raises(HTTPException) as refused:
                    await waiter
                assert refused.value.status_code == 503
        finally:
            release.set()
        assert (await leader).body == b"page"

    asyncio.run(exercise())


def test_page_worker_inherits_the_callers_stricter_database_budget():
    observed = []

    @flight.wait_for_coalesced_page
    def page():
        observed.append(budget_module._current.get())
        return Response(content=b"page")

    async def exercise():
        with budget_module.statement_budget(statement_ms=250, total_seconds=1):
            outer = budget_module._current.get()
            assert (await page()).body == b"page"
            return outer

    outer = asyncio.run(exercise())
    assert outer is not None and observed[0] is not None
    assert observed[0].statement_ms == 250
    assert observed[0].deadline == outer.deadline


def test_page_waiter_limit_returns_retryable_error_without_stranding_the_fill(monkeypatch):
    started, waiting, release = Event(), Event(), Event()

    class TrackingFuture(Future):
        def add_done_callback(self, callback):
            waiting.set()
            return super().add_done_callback(callback)

    monkeypatch.setattr(flight, "Future", TrackingFuture)
    monkeypatch.setattr(flight, "_PAGE_WAITERS", BoundedSemaphore(1))

    @flight.wait_for_coalesced_page
    def page():
        lookup = ReadCacheLookup(surface="page", cacheable=True, identity="same", fence="v1")

        def produce():
            started.set()
            assert release.wait(3)
            return Response(content=b"page"), ("page", {})

        return flight.serve_coalesced_read(lookup, record=lambda *_: None, produce=produce)

    async def exercise():
        leader = asyncio.create_task(page())
        assert await asyncio.to_thread(started.wait, 2)
        first_waiter = asyncio.create_task(page())
        try:
            assert await asyncio.to_thread(waiting.wait, 2)
            with pytest.raises(HTTPException) as refused:
                await page()
            assert refused.value.status_code == 503
            assert refused.value.headers == {"Retry-After": "1"}
        finally:
            release.set()
        assert (await leader).body == (await first_waiter).body == b"page"

    asyncio.run(exercise())
