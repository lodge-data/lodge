"""Detached page watchers do not retain a caller's request context."""

import asyncio
from contextvars import ContextVar
from threading import Event

from fastapi import Response

from backend.api.ontology import cohort_singleflight as flight
from backend.api.ontology import page_distributed_flight as distributed
from backend.api.ontology.read_cache import ReadCacheLookup


def test_remote_watch_runs_without_the_callers_context(monkeypatch):
    secret = ContextVar("test_request_context", default=None)
    ready = Event()
    seen = []
    monkeypatch.setattr(distributed, "claim", lambda *_a: distributed.Lease("remote", None))

    async def wait(_key):
        seen.append(secret.get())
        ready.set()

    monkeypatch.setattr(distributed, "wait_until_released", wait)

    @flight.wait_for_coalesced_page
    def page():
        lookup = ReadCacheLookup(surface="page", cacheable=True, identity="same", fence="v1")
        if ready.is_set():
            lookup.response = Response(content=b"page")

        def unexpected():
            raise AssertionError("remote fill should be reused")

        return flight.serve_coalesced_read(
            lookup,
            record=lambda *_: None,
            produce=unexpected,
            distributed=True,
        )

    async def exercise():
        token = secret.set("caller-specific data")
        try:
            assert (await page()).body == b"page"
            assert secret.get() == "caller-specific data"
        finally:
            secret.reset(token)

    asyncio.run(exercise())
    assert seen == [None]
