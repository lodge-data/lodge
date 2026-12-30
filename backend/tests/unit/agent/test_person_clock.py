"""The AI knows the person's day and time zone."""

from datetime import datetime, timezone

import pytest

from backend.api.research.person_clock import person_clock_message

pytestmark = pytest.mark.unit

LATE_EVENING_IN_CHICAGO = datetime(2026, 12, 30, 4, 30, tzinfo=timezone.utc)


def test_the_day_is_the_persons_own() -> None:
    message = person_clock_message([], "America/Chicago", now=LATE_EVENING_IN_CHICAGO)
    assert message is not None
    assert "Tuesday, December 29, 2026" in message["content"]
    assert "America/Chicago" in message["content"]


def test_it_is_said_once_a_day_and_again_after_a_move() -> None:
    first = person_clock_message([], "America/Chicago", now=LATE_EVENING_IN_CHICAGO)
    assert first is not None
    history = [first, {"role": "user", "content": "hi"}, {"role": "assistant", "content": None}]
    assert person_clock_message(history, "America/Chicago", now=LATE_EVENING_IN_CHICAGO) is None
    assert person_clock_message(history, "Europe/Paris", now=LATE_EVENING_IN_CHICAGO) is not None


@pytest.mark.parametrize("time_zone", [None, "", "Mars/Olympus", "../../etc/passwd"])
def test_an_unknown_zone_adds_nothing(time_zone: str | None) -> None:
    assert person_clock_message([], time_zone) is None
