"""Long jobs register a drain lease so deploys wait instead of killing them.

The deploy loop restarts app containers every time main moves. Agent runs
were already protected by ``run:active:*``; materializations and purges were
not, so a merge landing mid-job SIGKILLed it and left a half-built ontology.
These pin the lease contract: taken for the work, refreshed while it runs,
released after, and never able to fail the job itself.
"""

from __future__ import annotations

import pytest

import backend.core.ops.drain_lease as drain_lease
from backend.core.ops.drain_lease import JOB_ACTIVE_PREFIX, hold_drain_lease

pytestmark = pytest.mark.unit


class _FakeRedis:
    def __init__(self) -> None:
        self.keys: dict[str, str] = {}
        self.expire_calls: list[str] = []
        self.deleted: list[str] = []

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.keys[key] = value

    def expire(self, key: str, ttl: int) -> None:
        self.expire_calls.append(key)

    def delete(self, key: str) -> None:
        self.deleted.append(key)
        self.keys.pop(key, None)


def test_lease_is_held_for_the_work_and_released_after(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeRedis()
    monkeypatch.setattr(drain_lease, "_redis_client", lambda: fake)
    monkeypatch.setattr(drain_lease.socket, "gethostname", lambda: "worker-7f3a")

    with hold_drain_lease("materialize", label="mapping=abc") as key:
        assert key is not None
        assert key.startswith(f"{JOB_ACTIVE_PREFIX}materialize:")
        # The deploy gate scans for exactly this prefix while work is live,
        # and maps the holder's hostname to the one container it must spare.
        assert fake.keys[key] == "mapping=abc host=worker-7f3a"

    assert fake.deleted == [key]
    assert fake.keys == {}


def test_resumable_lease_advertises_handoff(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeRedis()
    monkeypatch.setattr(drain_lease, "_redis_client", lambda: fake)
    monkeypatch.setattr(drain_lease.socket, "gethostname", lambda: "worker-7f3a")

    with hold_drain_lease("project-branch", label="run=r1", resumable=True) as key:
        assert key is not None
        assert fake.keys[key] == "run=r1 host=worker-7f3a resume=handoff"


def test_a_failing_job_still_releases_its_lease(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeRedis()
    monkeypatch.setattr(drain_lease, "_redis_client", lambda: fake)

    with pytest.raises(RuntimeError):
        with hold_drain_lease("purge") as key:
            held = key
            raise RuntimeError("job blew up")

    # A crashed job must not wedge every future deploy behind its lease.
    assert fake.deleted == [held]


def test_redis_down_never_fails_the_job(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(drain_lease, "_redis_client", lambda: None)

    with hold_drain_lease("materialize") as key:
        # Fail-open: the work proceeds unprotected rather than aborting
        # because the deploy-coordination channel is unavailable.
        assert key is None


def test_lease_take_failure_is_not_fatal(monkeypatch: pytest.MonkeyPatch) -> None:
    class _Broken(_FakeRedis):
        def set(self, key: str, value: str, ex: int | None = None) -> None:
            raise ConnectionError("redis gone")

    monkeypatch.setattr(drain_lease, "_redis_client", lambda: _Broken())

    with hold_drain_lease("materialize") as key:
        assert key is None


def test_refresh_thread_is_a_daemon_and_stops_with_the_block(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeRedis()
    monkeypatch.setattr(drain_lease, "_redis_client", lambda: fake)
    # Refresh immediately so the thread ticks inside the block.
    monkeypatch.setattr(drain_lease, "LEASE_REFRESH_SECONDS", 0.01)
    import threading

    before = threading.active_count()
    with hold_drain_lease("materialize"):
        import time

        time.sleep(0.05)
    # Give the refresher a moment to observe the stop event.
    import time

    time.sleep(0.05)
    assert threading.active_count() <= before
    assert fake.expire_calls, "lease must be refreshed while the job runs"


def test_capped_lease_stops_renewing_after_max_seconds(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A wedged holder stops holding deploys once its cap passes."""
    import time

    fake = _FakeRedis()
    monkeypatch.setattr(drain_lease, "_redis_client", lambda: fake)
    monkeypatch.setattr(drain_lease, "LEASE_REFRESH_SECONDS", 0.01)

    with hold_drain_lease("scheduled-task", label="task=backup_daily", max_seconds=0.05) as key:
        time.sleep(0.2)
        renewals_at_cap = len(fake.expire_calls)
        time.sleep(0.1)
        # The key is left to its TTL: no renewal after the cap.
        assert len(fake.expire_calls) == renewals_at_cap
        assert 0 < renewals_at_cap <= 6

    # The block still releases its key when it ends.
    assert fake.deleted == [key]
