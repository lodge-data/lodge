"""A cancel poll runs its lookup at most once per interval, without blocking callers."""

from __future__ import annotations

import threading

import pytest

from backend.core.jobs.cancel_poll import CancelPoll


class _Clock:
    def __init__(self) -> None:
        self.now = 100.0

    def __call__(self) -> float:
        return self.now


class _Lookup:
    def __init__(self) -> None:
        self.calls = 0
        self.answer = False
        self.error: Exception | None = None

    def __call__(self) -> bool:
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.answer


def _check(lookup: _Lookup, clock: _Clock) -> CancelPoll:
    return CancelPoll(lookup, interval=1.0, clock=clock)


def test_asks_within_the_interval_share_one_lookup() -> None:
    lookup, clock = _Lookup(), _Clock()
    check = _check(lookup, clock)

    assert [check() for _ in range(50)] == [False] * 50
    assert lookup.calls == 1

    clock.now += 0.99
    assert check() is False
    assert lookup.calls == 1


def test_the_lookup_runs_again_once_the_interval_passes() -> None:
    lookup, clock = _Lookup(), _Clock()
    check = _check(lookup, clock)
    check()

    clock.now += 1.0
    lookup.answer = True

    assert check() is True
    assert lookup.calls == 2


def test_a_seen_cancellation_sticks_without_further_lookups() -> None:
    lookup, clock = _Lookup(), _Clock()
    lookup.answer = True
    check = _check(lookup, clock)

    assert check() is True
    lookup.answer = False
    clock.now += 60

    assert check() is True
    assert lookup.calls == 1


def test_a_failed_lookup_is_not_cached() -> None:
    lookup, clock = _Lookup(), _Clock()
    lookup.error = RuntimeError("connector credentials were revoked")
    check = _check(lookup, clock)

    with pytest.raises(RuntimeError, match="revoked"):
        check()
    with pytest.raises(RuntimeError, match="revoked"):
        check()
    assert lookup.calls == 2


def test_a_caller_does_not_wait_while_another_is_looking() -> None:
    entered, release = threading.Event(), threading.Event()
    calls: list[int] = []

    def slow_lookup() -> bool:
        calls.append(1)
        entered.set()
        assert release.wait(5)
        return False

    check = CancelPoll(slow_lookup, interval=1.0)
    worker = threading.Thread(target=check)
    worker.start()
    assert entered.wait(5)

    assert check() is False
    assert len(calls) == 1

    release.set()
    worker.join(5)
    assert not worker.is_alive()
