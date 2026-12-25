"""A waiting read must not reuse its pre-wait authorization memo."""

import asyncio
import uuid
from concurrent.futures import Future, ThreadPoolExecutor
from threading import Event

import pytest
from fastapi import HTTPException, Response

from backend.api.ontology import cohort_singleflight as flight
from backend.api.ontology import page_distributed_flight as distributed
from backend.api.ontology.read_cache import ReadCacheLookup
from backend.core.auth.asset_capability import verify_project_capability
from backend.core.auth.base import AuthUser
from backend.core.authz import resolver
from backend.core.authz.memo import authz_memo_scope
from backend.modules.ontology.timeseries.summary_projection_wait import (
    wait_for_cold_summary_projection,
)


@pytest.fixture
def authority(monkeypatch):
    project = uuid.uuid4()
    user = AuthUser(user_id=str(uuid.uuid4()), email="viewer@example.test", display_name="Viewer")
    revoked = Event()
    grant = resolver.ProjectAuthz(
        project_id=project,
        capabilities=frozenset({"ontology.data.read"}),
        role_keys=("viewer",),
        role_ids=(),
        public_label="viewer",
        source="direct",
    )
    monkeypatch.setattr(
        resolver, "_resolve_uncached", lambda *_a, **_k: None if revoked.is_set() else grant
    )

    def verify():
        verify_project_capability(None, project, user, "ontology.data.read")  # type: ignore[arg-type]

    return verify, revoked


def test_page_waiter_rechecks_authorization_after_a_concurrent_revocation(authority, monkeypatch):
    verify, revoked = authority
    started, waiting, release = Event(), Event(), Event()

    class TrackingFuture(Future):
        def add_done_callback(self, callback):
            waiting.set()
            return super().add_done_callback(callback)

    monkeypatch.setattr(flight, "Future", TrackingFuture)

    @flight.wait_for_coalesced_page
    def page(reader):
        verify()
        lookup = ReadCacheLookup(surface="page", cacheable=True, identity="page", fence="v1")

        def produce():
            if reader == "owner":
                started.set()
                assert release.wait(5)
            return Response(content=b"private"), ("page", {})

        return flight.serve_coalesced_read(lookup, record=lambda *_: None, produce=produce)

    async def request(reader):
        with authz_memo_scope():
            return await page(reader)

    async def exercise():
        leader = asyncio.create_task(request("owner"))
        assert await asyncio.to_thread(started.wait, 3)
        viewer = asyncio.create_task(request("viewer"))
        try:
            assert await asyncio.to_thread(waiting.wait, 3)
            revoked.set()
        finally:
            release.set()
        assert (await leader).body == b"private"
        with pytest.raises(HTTPException) as refused:
            await viewer
        assert refused.value.status_code == 404

    asyncio.run(exercise())


def test_cohort_waiter_rechecks_authorization_after_a_concurrent_revocation(authority, monkeypatch):
    verify, revoked = authority
    started, waiting, release = Event(), Event(), Event()

    class TrackingFuture(Future):
        def add_done_callback(self, callback):
            waiting.set()
            return super().add_done_callback(callback)

    monkeypatch.setattr(flight, "Future", TrackingFuture)

    @flight.wait_for_coalesced_cohort
    @wait_for_cold_summary_projection
    def cohort(reader):
        verify()
        lookup = ReadCacheLookup(surface="cohort", cacheable=True, identity="cohort", fence="v1")

        def produce():
            if reader == "owner":
                started.set()
                assert release.wait(5)
            return Response(content=b"private"), ("cohort", {})

        return flight.serve_coalesced_read(lookup, record=lambda *_: None, produce=produce)

    def request(reader):
        with authz_memo_scope():
            return asyncio.run(cohort(reader))

    with ThreadPoolExecutor(max_workers=2) as pool:
        leader = pool.submit(request, "owner")
        assert started.wait(3)
        viewer = pool.submit(request, "viewer")
        try:
            assert waiting.wait(3)
            revoked.set()
        finally:
            release.set()
        assert leader.result().body == b"private"
        with pytest.raises(HTTPException) as refused:
            viewer.result()
        assert refused.value.status_code == 404


def test_remote_page_waiter_rechecks_authorization_after_a_concurrent_revocation(
    authority, monkeypatch
):
    verify, revoked = authority
    waiting, release = Event(), Event()
    monkeypatch.setattr(distributed, "claim", lambda *_a: distributed.Lease("held", None))

    async def wait(_key):
        waiting.set()
        assert await asyncio.to_thread(release.wait, 5)

    monkeypatch.setattr(distributed, "wait_until_released", wait)

    @flight.wait_for_coalesced_page
    def page():
        verify()
        lookup = ReadCacheLookup(surface="page", cacheable=True, identity="remote", fence="v1")
        return flight.serve_coalesced_read(
            lookup,
            record=lambda *_: None,
            produce=lambda: (Response(content=b"private"), ("page", {})),
            distributed=True,
        )

    async def exercise():
        with authz_memo_scope():
            viewer = asyncio.create_task(page())
            try:
                assert await asyncio.to_thread(waiting.wait, 3)
                revoked.set()
            finally:
                release.set()
            with pytest.raises(HTTPException) as refused:
                await viewer
            assert refused.value.status_code == 404

    asyncio.run(exercise())


def test_remote_cohort_waiter_rechecks_authorization_after_a_concurrent_revocation(
    authority, monkeypatch
):
    verify, revoked = authority
    waiting, release = Event(), Event()
    monkeypatch.setattr(distributed, "claim", lambda *_a: distributed.Lease("held", None))

    async def wait(_key):
        waiting.set()
        assert await asyncio.to_thread(release.wait, 5)

    monkeypatch.setattr(distributed, "wait_until_released", wait)

    @flight.wait_for_coalesced_cohort
    @wait_for_cold_summary_projection
    def cohort():
        verify()
        lookup = ReadCacheLookup(surface="cohort", cacheable=True, identity="remote", fence="v1")
        return flight.serve_coalesced_read(
            lookup,
            record=lambda *_: None,
            produce=lambda: (Response(content=b"private"), ("cohort", {})),
            distributed=True,
        )

    async def exercise():
        with authz_memo_scope():
            viewer = asyncio.create_task(cohort())
            try:
                assert await asyncio.to_thread(waiting.wait, 3)
                revoked.set()
            finally:
                release.set()
            with pytest.raises(HTTPException) as refused:
                await viewer
            assert refused.value.status_code == 404

    asyncio.run(exercise())
