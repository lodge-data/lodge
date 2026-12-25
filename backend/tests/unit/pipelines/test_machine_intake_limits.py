"""Per-source message-rate and daily-volume ceilings."""

from __future__ import annotations

import uuid

import fakeredis
import pytest

from backend.config import settings
from backend.modules.machine_intake.limits import THROTTLED_PREFIX, admit

pytestmark = pytest.mark.unit

NOW = 1_772_431_200.0  # 2026-03-02 06:00:00 UTC


@pytest.fixture
def redis():
    return fakeredis.FakeRedis()


@pytest.fixture(autouse=True)
def small_limits(monkeypatch):
    monkeypatch.setattr(settings, "machine_intake_messages_per_minute", 10)
    monkeypatch.setattr(settings, "machine_intake_daily_bytes", 1000)


def test_a_batch_within_both_ceilings_is_admitted(redis) -> None:
    assert admit(uuid.uuid4(), 5, 400, now=NOW, redis_client=redis).admitted


def test_the_minute_ceiling_refuses_the_batch_that_crosses_it_and_names_the_limit(redis) -> None:
    source = uuid.uuid4()
    assert admit(source, 8, 10, now=NOW, redis_client=redis).admitted

    verdict = admit(source, 3, 10, now=NOW, redis_client=redis)

    assert not verdict.admitted
    assert verdict.reason.startswith(THROTTLED_PREFIX)
    assert "10 messages per minute" in verdict.reason
    assert 1 <= verdict.retry_after <= 61


def test_a_refused_batch_is_not_charged_so_a_smaller_retry_fits(redis) -> None:
    source = uuid.uuid4()
    admit(source, 8, 10, now=NOW, redis_client=redis)
    assert not admit(source, 3, 10, now=NOW, redis_client=redis).admitted

    assert admit(source, 2, 10, now=NOW, redis_client=redis).admitted


def test_the_window_resets_the_next_minute(redis) -> None:
    source = uuid.uuid4()
    admit(source, 10, 10, now=NOW, redis_client=redis)

    assert admit(source, 10, 10, now=NOW + 60, redis_client=redis).admitted


def test_the_daily_byte_quota_refuses_until_midnight_utc(redis) -> None:
    source = uuid.uuid4()
    assert admit(source, 1, 900, now=NOW, redis_client=redis).admitted

    verdict = admit(source, 1, 200, now=NOW + 120, redis_client=redis)

    assert not verdict.admitted
    assert "daily volume" in verdict.reason and "00:00 UTC" in verdict.reason
    assert verdict.retry_after == int(86400 - (NOW + 120) % 86400) + 1
    assert admit(source, 1, 200, now=NOW + 86400, redis_client=redis).admitted


def test_sources_are_limited_independently(redis) -> None:
    noisy, quiet = uuid.uuid4(), uuid.uuid4()
    admit(noisy, 10, 10, now=NOW, redis_client=redis)

    assert not admit(noisy, 1, 1, now=NOW, redis_client=redis).admitted
    assert admit(quiet, 1, 1, now=NOW, redis_client=redis).admitted


def test_an_unavailable_limiter_does_not_stop_plant_data() -> None:
    class Broken:
        def pipeline(self, transaction=False):
            raise ConnectionError("redis down")

    assert admit(uuid.uuid4(), 1000, 10**9, now=NOW, redis_client=Broken()).admitted
