"""The scheduler wakes a held-record drain within seconds, one at a time.

A record hold hides a new or changed record from every reader until it is
classified. Ordinary writes never asked a worker to run, so a held record
waited for the one-minute drain and then behind hour-long rule applications.
"""

from __future__ import annotations

import pytest

from backend.workers import access_governance, access_hold_loop

pytestmark = pytest.mark.unit


class _Result:
    def __init__(self, value: object) -> None:
        self._value = value

    def one(self) -> object:
        return self._value

    def scalar_one(self) -> object:
        return self._value


class _Connection:
    """Answers the hold stats with (held, oldest, review_held, review_oldest)."""

    def __init__(
        self, held: int, oldest: float, queued: bool, review: tuple[int, float] = (0, 0.0)
    ) -> None:
        self.stats = (held, oldest, *review)
        self.queued = queued
        self.probed = False
        self.rolled_back = False

    def __enter__(self) -> _Connection:
        return self

    def __exit__(self, *exc: object) -> None:
        return None

    def exec_driver_sql(self, statement: str) -> None:
        assert statement.startswith("SET statement_timeout")

    def execute(self, statement: object) -> _Result:
        if statement is access_hold_loop.HOLD_STATS:
            return _Result(self.stats)
        assert statement is access_hold_loop.HELD_CHECK_QUEUED
        self.probed = True
        return _Result(self.queued)

    def rollback(self) -> None:
        self.rolled_back = True


class _Engine:
    def __init__(
        self,
        held: int = 0,
        oldest: float = 0.0,
        queued: bool = False,
        error: Exception | None = None,
        review: tuple[int, float] = (0, 0.0),
    ) -> None:
        self.connection = _Connection(held, oldest, queued, review)
        self.error = error

    def connect(self) -> _Connection:
        if self.error:
            raise self.error
        return self.connection


def _gauge(gauge) -> float:
    return gauge._value.get()


def test_a_pass_with_held_records_exports_them_and_kicks_a_drain() -> None:
    kicks: list[bool] = []
    engine = _Engine(3, 42.5, queued=True)

    assert access_hold_loop.run_pass(engine, lambda: kicks.append(True) or True) is True

    assert kicks == [True]
    assert _gauge(access_hold_loop.HELD_RECORDS) == 3
    assert _gauge(access_hold_loop.OLDEST_HOLD_SECONDS) == 42.5
    assert _gauge(access_hold_loop.LAST_SUCCESS) > 0
    assert engine.connection.rolled_back


def test_a_pass_with_nothing_held_sends_nothing_and_clears_the_gauges() -> None:
    kicks: list[bool] = []
    access_hold_loop.HELD_RECORDS.set(9)

    engine = _Engine()
    assert access_hold_loop.run_pass(engine, lambda: kicks.append(True) or True)

    assert kicks == []
    # Nothing held: the queued-check probe is skipped.
    assert not engine.connection.probed
    assert _gauge(access_hold_loop.HELD_RECORDS) == 0
    assert _gauge(access_hold_loop.OLDEST_HOLD_SECONDS) == 0


def test_holds_with_no_queued_check_are_exported_but_send_no_drain() -> None:
    """A rule application or a check that failed for good: a drain has nothing to lease."""
    kicks: list[bool] = []

    assert access_hold_loop.run_pass(
        _Engine(2, 900.0, queued=False), lambda: kicks.append(True) or True
    )

    assert kicks == []
    assert _gauge(access_hold_loop.HELD_RECORDS) == 2
    # Still exported, so LodgeAccessHoldsStale pages on a record nothing will release.
    assert _gauge(access_hold_loop.OLDEST_HOLD_SECONDS) == 900.0


def test_review_wait_holds_get_their_own_gauges_and_send_no_drain() -> None:
    """Holds waiting on a sheet re-approval never feed the worker-stuck gauges."""
    kicks: list[bool] = []
    engine = _Engine(0, 0.0, review=(17, 345600.0))

    assert access_hold_loop.run_pass(engine, lambda: kicks.append(True) or True)

    assert _gauge(access_hold_loop.HELD_RECORDS) == 0
    assert _gauge(access_hold_loop.OLDEST_HOLD_SECONDS) == 0
    assert _gauge(access_hold_loop.REVIEW_HELD_RECORDS) == 17
    assert _gauge(access_hold_loop.OLDEST_REVIEW_HOLD_SECONDS) == 345600.0
    # Nothing a worker can lease: a queued check would have made them worker-wait.
    assert not engine.connection.probed
    assert kicks == []


def test_a_failed_read_never_raises_and_does_not_count_as_success() -> None:
    access_hold_loop.LAST_SUCCESS.set(1.0)
    kicks: list[bool] = []

    ok = access_hold_loop.run_pass(
        _Engine(error=ConnectionError("db down")), lambda: kicks.append(True) or True
    )

    assert ok is False
    assert kicks == []
    assert _gauge(access_hold_loop.LAST_SUCCESS) == 1.0


def test_a_failed_kick_never_raises_and_does_not_count_as_success() -> None:
    access_hold_loop.LAST_SUCCESS.set(1.0)

    def unreachable() -> bool:
        raise ConnectionError("redis is down")

    assert access_hold_loop.run_pass(_Engine(1, 5.0, queued=True), unreachable) is False
    # The age is still exported, so the stale-hold alert sees it.
    assert _gauge(access_hold_loop.OLDEST_HOLD_SECONDS) == 5.0
    assert _gauge(access_hold_loop.LAST_SUCCESS) == 1.0


def test_the_loop_thread_runs_passes_and_stops(monkeypatch: pytest.MonkeyPatch) -> None:
    import threading
    from contextlib import nullcontext

    passes = threading.Event()
    monkeypatch.setattr(access_hold_loop, "scheduler_access_scope", nullcontext)
    monkeypatch.setattr(access_hold_loop, "run_pass", lambda engine, kick: passes.set() or True)
    monkeypatch.setattr(
        "backend.workers.system_database.create_system_engine",
        lambda **kwargs: type("E", (), {"dispose": lambda self: None})(),
    )

    stop = access_hold_loop.start_access_hold_loop(lambda: True, interval_seconds=0.01)
    try:
        assert passes.wait(timeout=5)
    finally:
        stop()
    assert not any(t.name == "access-holds" and t.is_alive() for t in threading.enumerate())


@pytest.fixture
def redis(redis_client):
    """The suite's fakeredis, wiped between tests (backend/tests/conftest.py)."""
    return redis_client


def test_a_kick_sends_one_drain_while_one_is_waiting_or_running(
    redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    sent: list[dict] = []
    monkeypatch.setattr(
        access_governance.drain_held_records, "send_with_options", lambda **kw: sent.append(kw)
    )

    assert access_governance.kick_held_records() is True
    assert access_governance.kick_held_records() is False
    assert sent == [{"tenant_id": None}]
    ttl = redis.ttl(access_governance.HELD_DRAIN_KEY)
    assert 0 < ttl <= access_governance.HELD_DRAIN_TTL_SECONDS


def test_a_kick_that_cannot_send_frees_the_slot_and_raises(
    redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    def unreachable(**kwargs):
        raise ConnectionError("broker down")

    monkeypatch.setattr(access_governance.drain_held_records, "send_with_options", unreachable)

    with pytest.raises(ConnectionError):
        access_governance.kick_held_records()
    assert not redis.exists(access_governance.HELD_DRAIN_KEY)


def test_the_held_drain_runs_on_the_access_lane_not_maintenance() -> None:
    assert access_governance.drain_held_records.queue_name == access_governance.VIEW_AS_QUEUE
    assert (
        access_governance.drain_held_records.queue_name
        != access_governance.drain_access_governance.queue_name
    )


def _drain_with(monkeypatch: pytest.MonkeyPatch, batches: list[int | Exception]) -> list[int]:
    seen: list[int] = []

    def batch(open_session) -> int:
        result = batches.pop(0)
        if isinstance(result, Exception):
            raise result
        seen.append(result)
        return result

    monkeypatch.setattr(
        "backend.modules.permissions.data_access.governance_worker.drain_held_batch", batch
    )
    monkeypatch.setattr(access_governance._runtime, "refresh_settings_overrides", lambda: None)
    return seen


def test_the_drain_renews_its_slot_each_batch_and_frees_it_when_done(
    redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    key = access_governance.HELD_DRAIN_KEY
    redis.set(key, "1", ex=5)
    ttls: list[int] = []

    def batch(open_session) -> int:
        ttls.append(redis.ttl(key))
        return [25, 7, 0][len(ttls) - 1]

    monkeypatch.setattr(
        "backend.modules.permissions.data_access.governance_worker.drain_held_batch", batch
    )
    monkeypatch.setattr(access_governance._runtime, "refresh_settings_overrides", lambda: None)

    access_governance.drain_held_records.fn()

    # Renewed to the full TTL before every batch, then freed at once.
    assert len(ttls) == 3
    assert all(ttl > 5 for ttl in ttls)
    assert not redis.exists(key)


def test_the_drain_stops_after_its_batch_budget(redis, monkeypatch: pytest.MonkeyPatch) -> None:
    budget = access_governance.HELD_BATCHES_PER_DRAIN
    seen = _drain_with(monkeypatch, [25] * (budget + 5))

    access_governance.drain_held_records.fn()

    assert len(seen) == budget
    assert not redis.exists(access_governance.HELD_DRAIN_KEY)


def test_a_failed_drain_still_frees_its_slot(redis, monkeypatch: pytest.MonkeyPatch) -> None:
    redis.set(access_governance.HELD_DRAIN_KEY, "1", ex=60)
    _drain_with(monkeypatch, [RuntimeError("db gone")])

    with pytest.raises(RuntimeError):
        access_governance.drain_held_records.fn()
    assert not redis.exists(access_governance.HELD_DRAIN_KEY)


def test_the_drain_runs_when_redis_is_unreachable(monkeypatch: pytest.MonkeyPatch) -> None:
    def unreachable():
        raise ConnectionError("redis is down")

    monkeypatch.setattr("backend.core.clients.redis.get_redis", unreachable)
    seen = _drain_with(monkeypatch, [3, 0])

    access_governance.drain_held_records.fn()

    assert seen == [3, 0]
