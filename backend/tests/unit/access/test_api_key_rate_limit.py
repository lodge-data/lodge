"""Unit tests for the per-API-key rate limiter."""

from __future__ import annotations

import uuid
from typing import Any

import pytest

from backend.modules.api_keys.rate_limit import (
    RateLimitCheck,
    check_rate_limit,
)

pytestmark = pytest.mark.unit


class FakePipeline:
    def __init__(self, store: dict[str, int]) -> None:
        self.store = store
        self._ops: list[tuple[str, str, Any]] = []

    def incr(self, key: str) -> "FakePipeline":
        self._ops.append(("incr", key, None))
        return self

    def expire(self, key: str, seconds: int) -> "FakePipeline":
        self._ops.append(("expire", key, seconds))
        return self

    def execute(self) -> list[Any]:
        results: list[Any] = []
        for op, key, _ in self._ops:
            if op == "incr":
                self.store[key] = self.store.get(key, 0) + 1
                results.append(self.store[key])
            else:
                results.append(True)
        return results


class FakeRedis:
    """Minimal Redis stand-in — just enough for the enforcer's
    pipeline(INCR, EXPIRE) path."""

    def __init__(self) -> None:
        self.store: dict[str, int] = {}

    def pipeline(self, transaction: bool = True) -> FakePipeline:
        return FakePipeline(self.store)


class RaisingRedis:
    def pipeline(self, transaction: bool = True):
        raise RuntimeError("redis out to lunch")


class TestCheckRateLimit:
    def test_none_limit_short_circuits(self) -> None:
        # No Redis call should happen when limit is None.
        fake = FakeRedis()
        result = check_rate_limit(uuid.uuid4(), None, redis_client=fake)
        assert result.admitted is True
        assert fake.store == {}

    def test_admits_under_limit(self) -> None:
        fake = FakeRedis()
        key_id = uuid.uuid4()
        # First 3 requests under a cap of 5.
        for _ in range(3):
            r = check_rate_limit(key_id, 5, redis_client=fake)
            assert r.admitted is True
        assert r.remaining == 2

    def test_rejects_over_limit(self) -> None:
        fake = FakeRedis()
        key_id = uuid.uuid4()
        for _ in range(5):
            check_rate_limit(key_id, 5, redis_client=fake)
        result = check_rate_limit(key_id, 5, redis_client=fake)
        assert result.admitted is False
        assert result.remaining == 0
        assert result.retry_after > 0

    def test_retry_after_is_positive_int(self) -> None:
        fake = FakeRedis()
        key_id = uuid.uuid4()
        for _ in range(3):
            check_rate_limit(key_id, 2, redis_client=fake, now=1_700_000_030.5)
        result = check_rate_limit(key_id, 2, redis_client=fake, now=1_700_000_030.5)
        # At 30.5s into the minute, ~30s remain until the bucket
        # rolls over. retry_after must be ≥1 so Retry-After never
        # says "retry now" on a denied request.
        assert result.admitted is False
        assert result.retry_after >= 1

    def test_zero_limit_rejects_without_touching_redis(self) -> None:
        fake = FakeRedis()
        # limit=0 → admit 0 → immediate reject without Redis.
        result = check_rate_limit(uuid.uuid4(), 0, redis_client=fake)
        assert result.admitted is False
        assert fake.store == {}

    def test_negative_limit_rejects(self) -> None:
        fake = FakeRedis()
        result = check_rate_limit(uuid.uuid4(), -5, redis_client=fake)
        assert result.admitted is False

    def test_buckets_per_minute(self) -> None:
        # Same key, different minutes → independent counters.
        fake = FakeRedis()
        key_id = uuid.uuid4()
        # 2 requests in minute A, 2 in minute B, cap is 2.
        check_rate_limit(key_id, 2, redis_client=fake, now=1_700_000_000.0)
        check_rate_limit(key_id, 2, redis_client=fake, now=1_700_000_000.0)
        # minute A is now full — 3rd request in A denied.
        a3 = check_rate_limit(key_id, 2, redis_client=fake, now=1_700_000_000.0)
        assert a3.admitted is False
        # minute B: fresh bucket, admitted.
        b1 = check_rate_limit(key_id, 2, redis_client=fake, now=1_700_000_060.0)
        assert b1.admitted is True

    def test_fails_open_on_redis_error(self) -> None:
        # Redis pipeline raises → enforcer admits and logs.
        result = check_rate_limit(uuid.uuid4(), 5, redis_client=RaisingRedis())
        assert result.admitted is True
        # ``remaining`` intentionally == limit here (enforcer
        # returns "conservative admit" state since we have no
        # real counter value to report).
        assert result.remaining == 5

    def test_return_type(self) -> None:
        result = check_rate_limit(uuid.uuid4(), None)
        assert isinstance(result, RateLimitCheck)
