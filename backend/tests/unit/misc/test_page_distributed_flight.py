"""Distinct API processes coordinate cold page fills without sharing authorization."""

from __future__ import annotations

import asyncio
import importlib.util
import sys
from threading import BoundedSemaphore, Event, Lock

import fakeredis
import fakeredis.aioredis
import pytest
import redis
from fastapi import HTTPException, Response
from starlette.background import BackgroundTask

from backend.api.ontology import cohort_singleflight
from backend.api.ontology import page_distributed_flight as distributed
from backend.api.ontology.read_cache import ReadCacheLookup
from backend.modules.ontology.read_cache import store


@pytest.fixture
def redis_pair(monkeypatch):
    server = fakeredis.FakeServer()
    sync = fakeredis.FakeRedis(server=server)
    asynchronous = fakeredis.aioredis.FakeRedis(server=server)
    monkeypatch.setattr(store, "_write_client", sync)
    monkeypatch.setattr(distributed.async_redis.Redis, "from_url", lambda *_a, **_k: asynchronous)
    return sync


@pytest.fixture
def replica():
    """Load the route coordinator with an independent process-local flight table."""
    name = "backend.api.ontology._test_second_page_replica"
    spec = importlib.util.spec_from_file_location(name, cohort_singleflight.__file__)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop(name, None)


def observe_remote_wait(monkeypatch, event):
    original = distributed.wait_until_released

    async def wait(key):
        event.set()
        await original(key)
    monkeypatch.setattr(distributed, "wait_until_released", wait)


def test_expired_owner_cannot_release_a_replacement_lease(redis_pair):
    old = distributed.claim("identity", "fence")
    assert old and old.token
    redis_pair.delete(old.key)
    new = distributed.claim("identity", "fence")
    assert new and new.token and new.token != old.token
    distributed.release(old)
    assert redis_pair.get(new.key) == new.token.encode()
    distributed.release(new)
    assert not redis_pair.exists(new.key)


def test_redis_failure_bypasses_the_distributed_lease(monkeypatch):
    def unavailable(*_a, **_k):
        raise redis.ConnectionError("unavailable")

    monkeypatch.setattr(store, "write_client", unavailable)
    assert distributed.claim("identity", "fence") is None


@pytest.mark.parametrize("revoke", [False, True])
def test_replicas_share_a_fill_only_after_reauthorization(redis_pair, replica, monkeypatch, revoke):
    started, release, remote_waiting = Event(), Event(), Event()
    cache: dict[str, bytes] = {}
    computes, checks, disclosures = [], [], []
    revoked = False

    observe_remote_wait(monkeypatch, remote_waiting)

    def route(node, reader):
        checks.append(reader)
        if reader == "viewer" and revoked:
            raise HTTPException(status_code=403, detail="revoked")
        lookup = ReadCacheLookup(surface="page", cacheable=True, identity="same", fence="v1")
        if "body" in cache:
            lookup.response = Response(content=cache["body"])
            lookup.hit_surface = "page"

        def produce():
            computes.append(reader)
            started.set()
            assert release.wait(5)
            response = Response(
                content=b"page", background=BackgroundTask(cache.update, body=b"page")
            )
            return response, ("page", {})

        return node.serve_coalesced_read(
            lookup,
            record=lambda *_: disclosures.append(reader),
            produce=produce,
            distributed=True,
        )

    first_page = cohort_singleflight.wait_for_coalesced_page(
        lambda: route(cohort_singleflight, "owner")
    )
    second_page = replica.wait_for_coalesced_page(lambda: route(replica, "viewer"))

    async def exercise():
        nonlocal revoked
        leader = asyncio.create_task(first_page())
        assert await asyncio.to_thread(started.wait, 3)
        try:
            [lease_key] = list(redis_pair.scan_iter("*:page-fill:*"))
            assert distributed.READ_BUDGET_SECONDS < redis_pair.ttl(lease_key) <= 65
            follower = asyncio.create_task(second_page())
            assert await asyncio.to_thread(remote_waiting.wait, 3)
            revoked = revoke
        finally:
            release.set()
        response = await leader
        assert response.background is not None
        await response.background()
        if revoke:
            with pytest.raises(HTTPException) as refused:
                await follower
            assert refused.value.status_code == 403
        else:
            assert (await follower).body == b"page"

    asyncio.run(exercise())
    assert computes == ["owner"]
    assert checks.count("viewer") == 2
    assert disclosures == ([] if revoke else ["viewer"])
    assert not list(redis_pair.scan_iter("*:page-fill:*"))


def test_remote_wait_failure_is_retryable_without_repeated_reads(redis_pair, replica, monkeypatch):
    lease = distributed.claim("same", "v1")
    assert lease and lease.token
    checks = []

    async def unavailable(_key):
        raise distributed.WaitUnavailable("redis disconnected")

    monkeypatch.setattr(distributed, "wait_until_released", unavailable)

    @replica.wait_for_coalesced_page
    def page():
        checks.append(1)
        lookup = ReadCacheLookup(surface="page", cacheable=True, identity="same", fence="v1")
        return replica.serve_coalesced_read(
            lookup,
            record=lambda *_: None,
            produce=lambda: pytest.fail("the remote owner has the lease"),
            distributed=True,
        )

    async def exercise():
        with pytest.raises(HTTPException) as refused:
            await page()
        assert refused.value.status_code == 503

    asyncio.run(exercise())
    assert checks == [1]
    assert replica._flights == {}
    distributed.release(lease)


def test_failed_owner_releases_waiters_to_compute(redis_pair, replica, monkeypatch):
    started, release, remote_waiting = Event(), Event(), Event()
    computes = []

    observe_remote_wait(monkeypatch, remote_waiting)

    def route(node, reader):
        lookup = ReadCacheLookup(surface="page", cacheable=True, identity="failure", fence="v1")

        def produce():
            computes.append(reader)
            if reader == "owner":
                started.set()
                assert release.wait(5)
                raise RuntimeError("leader failed")
            return Response(content=b"recovered"), ("page", {})

        return node.serve_coalesced_read(
            lookup, record=lambda *_: None, produce=produce, distributed=True
        )

    owner = cohort_singleflight.wait_for_coalesced_page(lambda: route(cohort_singleflight, "owner"))
    viewer = replica.wait_for_coalesced_page(lambda: route(replica, "viewer"))

    async def exercise():
        first = asyncio.create_task(owner())
        assert await asyncio.to_thread(started.wait, 3)
        second = asyncio.create_task(viewer())
        try:
            assert await asyncio.to_thread(remote_waiting.wait, 3)
        finally:
            release.set()
        with pytest.raises(RuntimeError, match="leader failed"):
            await first
        assert (await second).body == b"recovered"

    asyncio.run(exercise())
    assert computes == ["owner", "viewer"]
    assert not list(redis_pair.scan_iter("*:page-fill:*"))


def test_cancel_during_lease_claim_still_cleans_up_the_remote_flight(
    redis_pair, replica, monkeypatch
):
    lease = distributed.claim("interrupted", "v1")
    assert lease and lease.token
    entered, resume, remote_waiting = Event(), Event(), Event()
    original_claim = distributed.claim

    def claim(identity, fence):
        entered.set()
        assert resume.wait(5)
        return original_claim(identity, fence)

    monkeypatch.setattr(distributed, "claim", claim)
    observe_remote_wait(monkeypatch, remote_waiting)

    @replica.wait_for_coalesced_page
    def page():
        lookup = ReadCacheLookup(surface="page", cacheable=True, identity="interrupted", fence="v1")
        return replica.serve_coalesced_read(
            lookup,
            record=lambda *_: None,
            produce=lambda: pytest.fail("the remote owner has the lease"),
            distributed=True,
        )

    async def exercise():
        task = asyncio.create_task(page())
        assert await asyncio.to_thread(entered.wait, 3)
        task.cancel()
        resume.set()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert await asyncio.to_thread(remote_waiting.wait, 3)
        distributed.release(lease)
        async with asyncio.timeout(3):
            while replica._flights:
                await asyncio.sleep(0.01)

    asyncio.run(exercise())
    assert replica._REMOTE_FLIGHTS.acquire(blocking=False)
    replica._REMOTE_FLIGHTS.release()
    assert not list(redis_pair.scan_iter("*:page-fill:*"))


def test_remote_waiter_recomputes_after_the_data_fence_changes(redis_pair, replica, monkeypatch):
    started, release, remote_waiting = Event(), Event(), Event()
    changed = False
    cache: dict[str, bytes] = {}
    computes = []

    observe_remote_wait(monkeypatch, remote_waiting)

    def route(node, reader):
        fence = "new" if reader == "viewer" and changed else "old"
        lookup = ReadCacheLookup(surface="page", cacheable=True, identity="same", fence=fence)
        if fence in cache:
            lookup.response = Response(content=cache[fence])

        def produce():
            computes.append(fence)
            if reader == "owner":
                started.set()
                assert release.wait(5)
            response = Response(
                content=fence.encode(),
                background=BackgroundTask(cache.update, **{fence: fence.encode()}),
            )
            return response, ("page", {})

        return node.serve_coalesced_read(
            lookup, record=lambda *_: None, produce=produce, distributed=True
        )

    owner = cohort_singleflight.wait_for_coalesced_page(lambda: route(cohort_singleflight, "owner"))
    viewer = replica.wait_for_coalesced_page(lambda: route(replica, "viewer"))

    async def exercise():
        nonlocal changed
        first = asyncio.create_task(owner())
        assert await asyncio.to_thread(started.wait, 3)
        second = asyncio.create_task(viewer())
        try:
            assert await asyncio.to_thread(remote_waiting.wait, 3)
            changed = True
        finally:
            release.set()
        old = await first
        assert old.background is not None
        await old.background()
        new = await second
        assert new.body == b"new"
        assert new.background is not None
        await new.background()

    asyncio.run(exercise())
    assert computes == ["old", "new"]
    assert not list(redis_pair.scan_iter("*:page-fill:*"))


def test_canceling_a_remote_waiter_does_not_strand_other_waiters(redis_pair, replica, monkeypatch):
    started, release, remote_waiting = Event(), Event(), Event()
    cache: dict[str, bytes] = {}
    computes = []

    observe_remote_wait(monkeypatch, remote_waiting)

    def route(node, reader):
        lookup = ReadCacheLookup(surface="page", cacheable=True, identity="cancel", fence="v1")
        if "body" in cache:
            lookup.response = Response(content=cache["body"])

        def produce():
            computes.append(reader)
            started.set()
            assert release.wait(5)
            return Response(
                content=b"page", background=BackgroundTask(cache.update, body=b"page")
            ), ("page", {})

        return node.serve_coalesced_read(
            lookup, record=lambda *_: None, produce=produce, distributed=True
        )

    owner = cohort_singleflight.wait_for_coalesced_page(lambda: route(cohort_singleflight, "owner"))
    viewer = replica.wait_for_coalesced_page(lambda: route(replica, "viewer"))

    async def exercise():
        first = asyncio.create_task(owner())
        assert await asyncio.to_thread(started.wait, 3)
        canceled = asyncio.create_task(viewer())
        assert await asyncio.to_thread(remote_waiting.wait, 3)
        survivor = asyncio.create_task(viewer())
        canceled.cancel()
        with pytest.raises(asyncio.CancelledError):
            await canceled
        release.set()
        response = await first
        assert response.background is not None
        await response.background()
        assert (await survivor).body == b"page"

    asyncio.run(exercise())
    assert computes == ["owner"]
    assert not list(redis_pair.scan_iter("*:page-fill:*"))


def test_remote_replica_coalesces_many_waiters_into_one_redis_watch(
    redis_pair, replica, monkeypatch
):
    started, release, all_arrived = Event(), Event(), Event()
    cache: dict[str, bytes] = {}
    lock = Lock()
    counts = {"owner": 0, "viewer_checks": 0, "watch": 0}
    original_wait = distributed.wait_until_released

    async def wait(key):
        with lock:
            counts["watch"] += 1
        await original_wait(key)

    monkeypatch.setattr(distributed, "wait_until_released", wait)

    def route(node, reader):
        with lock:
            if reader == "viewer":
                counts["viewer_checks"] += 1
                if counts["viewer_checks"] == 64:
                    all_arrived.set()
        lookup = ReadCacheLookup(surface="page", cacheable=True, identity="fanout", fence="v1")
        if "body" in cache:
            lookup.response = Response(content=cache["body"])

        def produce():
            with lock:
                counts[reader] = counts.get(reader, 0) + 1
            started.set()
            assert release.wait(10)
            return Response(
                content=b"page", background=BackgroundTask(cache.update, body=b"page")
            ), ("page", {})

        return node.serve_coalesced_read(
            lookup, record=lambda *_: None, produce=produce, distributed=True
        )

    owner = cohort_singleflight.wait_for_coalesced_page(lambda: route(cohort_singleflight, "owner"))
    viewer = replica.wait_for_coalesced_page(lambda: route(replica, "viewer"))

    async def exercise():
        first = asyncio.create_task(owner())
        assert await asyncio.to_thread(started.wait, 3)
        readers = [asyncio.create_task(viewer()) for _ in range(64)]
        try:
            assert await asyncio.to_thread(all_arrived.wait, 7)
        finally:
            release.set()
        response = await first
        assert response.background is not None
        await response.background()
        assert all(item.body == b"page" for item in await asyncio.gather(*readers))

    asyncio.run(exercise())
    assert counts == {"owner": 1, "viewer_checks": 128, "watch": 1}
    assert not list(redis_pair.scan_iter("*:page-fill:*"))


def test_a_failed_cache_write_still_releases_the_owner_lease(redis_pair):
    lease = distributed.claim("write-failure", "v1")
    assert lease and lease.token

    def fail():
        raise RuntimeError("cache write failed")

    response = Response(content=b"page", background=BackgroundTask(fail))
    assert distributed.release_after_response(response, lease)
    assert response.background is not None

    async def exercise():
        with pytest.raises(RuntimeError, match="cache write failed"):
            await response.background()

    asyncio.run(exercise())
    assert not redis_pair.exists(lease.key)


def test_remote_watch_capacity_returns_busy_without_stranding_a_flight(
    redis_pair, replica, monkeypatch
):
    lease = distributed.claim("at-capacity", "v1")
    assert lease and lease.token
    monkeypatch.setattr(replica, "_REMOTE_FLIGHTS", BoundedSemaphore(0))

    @replica.wait_for_coalesced_page
    def page():
        lookup = ReadCacheLookup(surface="page", cacheable=True, identity="at-capacity", fence="v1")
        return replica.serve_coalesced_read(
            lookup,
            record=lambda *_: None,
            produce=lambda: pytest.fail("the remote owner has the lease"),
            distributed=True,
        )

    async def exercise():
        with pytest.raises(HTTPException) as refused:
            await page()
        assert refused.value.status_code == 503
        assert refused.value.headers == {"Retry-After": "1"}

    asyncio.run(exercise())
    assert replica._flights == {}
    distributed.release(lease)
    assert not redis_pair.exists(lease.key)


def test_a_fill_completed_during_lease_claim_is_reused(redis_pair, replica, monkeypatch):
    original_claim = distributed.claim
    ready = False
    checks, computes = [], []

    def claim(identity, fence):
        nonlocal ready
        ready = True  # Another process stored the matching page before this claim.
        return original_claim(identity, fence)

    monkeypatch.setattr(distributed, "claim", claim)
    monkeypatch.setattr(store, "read_entry", lambda *_a: object() if ready else None)

    @replica.wait_for_coalesced_page
    def page():
        checks.append(1)
        lookup = ReadCacheLookup(surface="page", cacheable=True, identity="race", fence="v1")
        if ready:
            lookup.response = Response(content=b"page")
        return replica.serve_coalesced_read(
            lookup,
            record=lambda *_: None,
            produce=lambda: (computes.append(1), None),
            distributed=True,
        )

    assert asyncio.run(page()).body == b"page"
    assert checks == [1, 1]
    assert computes == []
    assert not list(redis_pair.scan_iter("*:page-fill:*"))
