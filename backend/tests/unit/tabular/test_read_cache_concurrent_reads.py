"""Concurrent cache hits share only the same identity and current fence."""

from concurrent.futures import Future, ThreadPoolExecutor
from threading import Barrier, Event, Lock

import redis

from backend.modules.ontology.read_cache import store


def _write(identity, fence, body):
    assert store.write_entry(
        identity=identity,
        fence=fence,
        etag='"test"',
        details={"surface": "test"},
        gzip_body=body,
        spec=None,
        recent=True,
    )


def test_parallel_reads_of_a_large_entry_share_one_redis_fetch(read_cache_redis, monkeypatch):
    body = b"x" * 2_585_104
    _write("same", "revision-a", body)
    started, release = Event(), Event()
    all_waiting = Event()
    calls = []
    waiting_lock = Lock()
    waiting = 0

    class TrackingFuture(Future):
        def result(self, timeout=None):
            nonlocal waiting
            with waiting_lock:
                waiting += 1
                if waiting == 7:
                    all_waiting.set()
            return super().result(timeout=timeout)

    class DelayedRead:
        def get(self, key):
            calls.append(key)
            started.set()
            assert release.wait(2)
            return read_cache_redis.get(key)

    monkeypatch.setattr(store, "read_client", lambda: DelayedRead())
    monkeypatch.setattr(store, "Future", TrackingFuture)
    with ThreadPoolExecutor(max_workers=8) as pool:
        leader = pool.submit(store.read_entry, "same", "revision-a")
        assert started.wait(2)
        followers = [pool.submit(store.read_entry, "same", "revision-a") for _ in range(7)]
        assert all_waiting.wait(2)
        release.set()
        results = [leader.result(), *(future.result() for future in followers)]
    assert len(calls) == 1
    assert all(result is not None and result.gzip_body == body for result in results)
    assert not store._inflight_reads


def test_different_fences_do_not_share_a_result(read_cache_redis, monkeypatch):
    _write("same", "revision-a", b"body")
    both_started = Barrier(2)
    calls = []
    lock = Lock()

    class SimultaneousRead:
        def get(self, key):
            with lock:
                calls.append(key)
            both_started.wait(timeout=2)
            return read_cache_redis.get(key)

    monkeypatch.setattr(store, "read_client", lambda: SimultaneousRead())
    with ThreadPoolExecutor(max_workers=2) as pool:
        current = pool.submit(store.read_entry, "same", "revision-a")
        stale = pool.submit(store.read_entry, "same", "revision-b")
        assert current.result().gzip_body == b"body"
        assert stale.result() is None
    assert len(calls) == 2


def test_failed_fetch_releases_waiters_and_allows_later_recovery(read_cache_redis, monkeypatch):
    _write("same", "revision-a", b"body")

    class Unavailable:
        def get(self, _key):
            raise redis.TimeoutError("cache timeout")

    monkeypatch.setattr(store, "read_client", lambda: Unavailable())
    assert store.read_entry("same", "revision-a") is None
    assert not store._inflight_reads
    monkeypatch.setattr(store, "_breaker_open_until", 0.0)
    monkeypatch.setattr(store, "read_client", lambda: read_cache_redis)
    assert store.read_entry("same", "revision-a").gzip_body == b"body"


def test_waiting_for_an_unresponsive_fetch_is_bounded(read_cache_redis, monkeypatch):
    _write("same", "revision-a", b"body")
    started, release = Event(), Event()

    class StalledRead:
        def get(self, key):
            started.set()
            assert release.wait(2)
            return read_cache_redis.get(key)

    monkeypatch.setattr(store, "read_client", lambda: StalledRead())
    monkeypatch.setattr(store, "_READ_WAIT_SECONDS", 0.01)
    with ThreadPoolExecutor(max_workers=2) as pool:
        leader = pool.submit(store.read_entry, "same", "revision-a")
        assert started.wait(2)
        try:
            assert store.read_entry("same", "revision-a") is None
        finally:
            release.set()
        assert leader.result().gzip_body == b"body"
    assert not store._inflight_reads
