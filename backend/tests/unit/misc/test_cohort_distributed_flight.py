"""Replicas share open cohort fills only after each caller is reauthorized."""

import asyncio
import importlib.util
import sys
from threading import Event

import fakeredis
import fakeredis.aioredis
import pytest
from fastapi import HTTPException, Response
from starlette.background import BackgroundTask

from backend.api.ontology import cohort_singleflight as flight
from backend.api.ontology import page_distributed_flight as distributed
from backend.api.ontology.read_cache import ReadCacheLookup
from backend.modules.ontology.read_cache import store
from backend.modules.ontology.timeseries.summary_projection_wait import (
    wait_for_cold_summary_projection,
)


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
    name = "backend.api.ontology._test_second_cohort_replica"
    spec = importlib.util.spec_from_file_location(name, flight.__file__)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    yield module
    sys.modules.pop(name, None)


@pytest.mark.parametrize("revoke", [False, True])
def test_replicas_share_one_fill_after_rechecking_access(redis_pair, replica, monkeypatch, revoke):
    started, release, remote_waiting = Event(), Event(), Event()
    cache = {}
    computes, checks, disclosures = [], [], []
    revoked = False
    original_wait = distributed.wait_until_released

    async def wait(key):
        remote_waiting.set()
        await original_wait(key)

    monkeypatch.setattr(distributed, "wait_until_released", wait)
    for node in (flight, replica):
        monkeypatch.setattr(
            node,
            "respond_cohort",
            lambda _lookup, _result: Response(
                content=b"cohort", background=BackgroundTask(cache.update, body=b"cohort")
            ),
        )
        monkeypatch.setattr(node, "storable_cohort", lambda _result: ("cohort", {}))

    def read(node, reader):
        checks.append(reader)
        if reader == "viewer" and revoked:
            raise HTTPException(status_code=404, detail="Project not found")
        lookup = ReadCacheLookup(surface="cohort", cacheable=True, identity="same", fence="v1")
        if "body" in cache:
            lookup.response = Response(content=cache["body"])
            lookup.hit_surface = "cohort"

        def compute():
            computes.append(reader)
            started.set()
            assert release.wait(5)
            return {"items": []}

        return node.serve_coalesced_cohort(
            lookup, record=lambda *_: disclosures.append(reader), compute=compute
        )

    first = flight.wait_for_coalesced_cohort(
        wait_for_cold_summary_projection(lambda: read(flight, "owner"))
    )
    second = replica.wait_for_coalesced_cohort(
        wait_for_cold_summary_projection(lambda: read(replica, "viewer"))
    )

    async def exercise():
        nonlocal revoked
        leader = asyncio.create_task(first())
        assert await asyncio.to_thread(started.wait, 3)
        follower = asyncio.create_task(second())
        try:
            assert await asyncio.to_thread(remote_waiting.wait, 3)
            revoked = revoke
        finally:
            release.set()
        response = await leader
        assert response.background is not None
        # A remote reader must not take over while the owner's cache write is pending.
        await asyncio.sleep(0.25)
        assert not follower.done()
        await response.background()
        if revoke:
            with pytest.raises(HTTPException) as refused:
                await follower
            assert refused.value.status_code == 404
        else:
            assert (await follower).body == b"cohort"

    asyncio.run(exercise())
    assert computes == ["owner"]
    assert checks.count("viewer") == 2
    assert disclosures == ([] if revoke else ["viewer"])
    assert not list(redis_pair.scan_iter("*:page-fill:*"))


def test_unobservable_remote_cohort_returns_retryable_warming(monkeypatch):
    monkeypatch.setattr(distributed, "claim", lambda *_args: distributed.Lease("held", None))

    async def unavailable(_key):
        raise distributed.WaitUnavailable()

    monkeypatch.setattr(distributed, "wait_until_released", unavailable)

    @flight.wait_for_coalesced_cohort
    @wait_for_cold_summary_projection
    def route():
        return flight.serve_coalesced_cohort(
            ReadCacheLookup(surface="cohort", cacheable=True, identity="unavailable", fence="v1"),
            record=lambda *_: None,
            compute=lambda: pytest.fail("remote fill should not run locally"),
        )

    with pytest.raises(HTTPException) as refused:
        asyncio.run(route())
    assert refused.value.status_code == 503
    assert refused.value.detail["code"] == "summary_projection_warming"
    assert not flight._flights


def test_replicas_do_not_share_across_different_data_fences(redis_pair, replica, monkeypatch):
    from threading import Barrier

    both_started = Barrier(2)
    for node in (flight, replica):
        monkeypatch.setattr(node, "respond_cohort", lambda *_args: Response(content=b"cohort"))
        monkeypatch.setattr(node, "storable_cohort", lambda _result: ("cohort", {}))

    def read(node, fence):
        def compute():
            both_started.wait(timeout=3)
            return {"items": []}

        return node.serve_coalesced_cohort(
            ReadCacheLookup(surface="cohort", cacheable=True, identity="same", fence=fence),
            record=lambda *_: None,
            compute=compute,
        )

    first = flight.wait_for_coalesced_cohort(
        wait_for_cold_summary_projection(lambda: read(flight, "version-1"))
    )
    second = replica.wait_for_coalesced_cohort(
        wait_for_cold_summary_projection(lambda: read(replica, "version-2"))
    )

    async def exercise():
        responses = await asyncio.gather(first(), second())
        assert [response.body for response in responses] == [b"cohort", b"cohort"]

    asyncio.run(exercise())
    assert not list(redis_pair.scan_iter("*:page-fill:*"))
