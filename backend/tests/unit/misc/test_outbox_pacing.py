from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

import pytest

from backend.modules.communications.outbox_pacing import SendWindow, effective_daily_limit


def utc(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


@pytest.fixture
def weekday_window() -> SendWindow:
    return SendWindow(ZoneInfo("America/Chicago"), time(9), time(17), 8, frozenset(range(5)))


def test_caps_daily_attempts_and_rolls_friday_over_weekend(weekday_window):
    assert weekday_window.next_attempt(
        now=utc("2026-11-27T19:00"), attempts_today=8, last_attempt_at=utc("2026-11-27T18:55")
    ) == utc("2026-11-30T15:00")


def test_preserves_spacing_instead_of_catching_up(weekday_window):
    # Window is 15:00-23:00 UTC, limit 8. After 1 attempt at 18:58 UTC, 7 remain
    # in the 242 minutes until 23:00 -> spacing is 242 / 8 = 30m 15s (not burst).
    assert weekday_window.next_attempt(
        now=utc("2026-11-26T19:00"), attempts_today=1, last_attempt_at=utc("2026-11-26T18:58")
    ) == utc("2026-11-26T19:28:15")


def test_late_approval_fits_full_daily_queue_evenly():
    # 20 emails approved at 15:00 local (120 min left in 09:00-17:00 window).
    window = SendWindow(ZoneInfo("America/Chicago"), time(9), time(17), 20, frozenset(range(5)))
    now = utc("2026-12-21T21:00")  # 15:00 CST
    attempts = 0
    last = None
    sent = []
    for remaining in range(20, 0, -1):
        slot = window.next_attempt(
            now=now, attempts_today=attempts, last_attempt_at=last, queued_today=remaining
        )
        sent.append(slot)
        attempts += 1
        last = slot
        now = slot
    assert len(sent) == 20
    assert sent[0] == utc("2026-12-21T21:00")
    # Every gap after the first is 120 / 20 = 6 minutes, finishing cleanly before 23:00 UTC.
    assert sent[1] == utc("2026-12-21T21:06")
    assert sent[-1] == utc("2026-12-21T22:54")


def test_fewer_queued_than_limit_spreads_across_remaining_day():
    # 5 emails queued at 09:00 UTC in an 8-hour window with daily_limit=20.
    window = SendWindow(ZoneInfo("UTC"), time(9), time(17), 20, frozenset(range(7)))
    first = window.next_attempt(
        now=utc("2026-12-21T09:00"), attempts_today=0, last_attempt_at=None, queued_today=5
    )
    assert first == utc("2026-12-21T09:00")
    # 4 remaining in 480 min -> 480 / 5 = 96 min spacing.
    second = window.next_attempt(
        now=utc("2026-12-21T09:01"),
        attempts_today=1,
        last_attempt_at=first,
        queued_today=4,
    )
    assert second == utc("2026-12-21T10:36")


def test_late_burst_still_respects_one_minute_floor():
    # 20 emails with only 5 minutes left -> 1/min floor, never bursts in seconds.
    window = SendWindow(ZoneInfo("UTC"), time(9), time(17), 20, frozenset(range(7)))
    assert window.next_attempt(
        now=utc("2026-12-21T16:55:10"),
        attempts_today=1,
        last_attempt_at=utc("2026-12-21T16:55"),
        queued_today=19,
    ) == utc("2026-12-21T16:56")


def test_after_window_rolls_to_next_local_open(weekday_window):
    assert weekday_window.next_attempt(
        now=utc("2026-11-26T23:00"), attempts_today=0, last_attempt_at=None
    ) == utc("2026-11-27T15:00")


def test_spring_forward_keeps_local_business_hours():
    window = SendWindow(ZoneInfo("America/Chicago"), time(9), time(17), 8, frozenset(range(7)))
    assert window.next_attempt(
        now=utc("2026-03-08T02:00"), attempts_today=8, last_attempt_at=utc("2026-03-07T22:00")
    ) == utc("2026-03-08T14:00")


def test_large_daily_limit_still_spaces_attempts():
    window = SendWindow(ZoneInfo("UTC"), time(9), time(9, 1), 100, frozenset(range(7)))
    assert window.next_attempt(
        now=utc("2026-11-26T09:00:05"), attempts_today=1, last_attempt_at=utc("2026-11-26T09:00")
    ) == utc("2026-11-27T09:00")


def test_warmup_ramps_from_five_by_five_every_four_local_days():
    tz = ZoneInfo("America/Chicago")
    started = utc("2026-12-21T15:00")  # Dec 21 09:00 CT
    assert effective_daily_limit(20, warmup_started_at=None, now=started, tz=tz) == 20
    assert effective_daily_limit(20, warmup_started_at=started, now=started, tz=tz) == 5
    assert (
        effective_daily_limit(20, warmup_started_at=started, now=utc("2026-12-24T18:00"), tz=tz)
        == 5
    )
    assert (
        effective_daily_limit(20, warmup_started_at=started, now=utc("2026-12-25T15:00"), tz=tz)
        == 10
    )
    assert (
        effective_daily_limit(20, warmup_started_at=started, now=utc("2026-12-29T15:00"), tz=tz)
        == 15
    )
    assert (
        effective_daily_limit(20, warmup_started_at=started, now=utc("2027-01-02T15:00"), tz=tz)
        == 20
    )
    assert (
        effective_daily_limit(20, warmup_started_at=started, now=utc("2027-02-01T15:00"), tz=tz)
        == 20
    )
    assert effective_daily_limit(3, warmup_started_at=started, now=started, tz=tz) == 3
