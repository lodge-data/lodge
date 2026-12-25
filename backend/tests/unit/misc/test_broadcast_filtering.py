"""Tests for the broadcast message filter/sort helper used by the public endpoint."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from backend.api.broadcast import _filter_and_sort
from backend.models.communications.broadcast_messages import BroadcastMessage

pytestmark = pytest.mark.unit


def _make(
    message: str = "hello",
    severity: str = "info",
    starts_at: datetime | None = None,
    ends_at: datetime | None = None,
    dismissible: bool = True,
) -> BroadcastMessage:
    return BroadcastMessage(
        id=uuid.uuid4(),
        message=message,
        severity=severity,
        starts_at=starts_at,
        ends_at=ends_at,
        dismissible=dismissible,
        target_audience="all",
    )


NOW = datetime(2026, 4, 8, 12, 0, 0, tzinfo=timezone.utc)


class TestTimeWindowFilter:
    def test_no_window_is_always_active(self):
        msg = _make()
        result = _filter_and_sort([msg], NOW)
        assert len(result) == 1

    def test_starts_in_past_is_active(self):
        msg = _make(starts_at=NOW - timedelta(hours=1))
        result = _filter_and_sort([msg], NOW)
        assert len(result) == 1

    def test_starts_in_future_is_inactive(self):
        msg = _make(starts_at=NOW + timedelta(hours=1))
        result = _filter_and_sort([msg], NOW)
        assert result == []

    def test_ends_in_future_is_active(self):
        msg = _make(ends_at=NOW + timedelta(hours=1))
        result = _filter_and_sort([msg], NOW)
        assert len(result) == 1

    def test_ends_in_past_is_inactive(self):
        msg = _make(ends_at=NOW - timedelta(hours=1))
        result = _filter_and_sort([msg], NOW)
        assert result == []

    def test_ends_exactly_now_is_inactive(self):
        """ends_at is exclusive: a message ending right now should disappear."""
        msg = _make(ends_at=NOW)
        result = _filter_and_sort([msg], NOW)
        assert result == []

    def test_starts_exactly_now_is_active(self):
        """starts_at is inclusive: a message starting right now should appear."""
        msg = _make(starts_at=NOW)
        result = _filter_and_sort([msg], NOW)
        assert len(result) == 1

    def test_both_bounds_windowed(self):
        msg = _make(
            starts_at=NOW - timedelta(hours=1),
            ends_at=NOW + timedelta(hours=1),
        )
        result = _filter_and_sort([msg], NOW)
        assert len(result) == 1


class TestSeveritySort:
    def test_critical_before_warning_before_info(self):
        info = _make("info msg", severity="info")
        warning = _make("warning msg", severity="warning")
        critical = _make("critical msg", severity="critical")

        # Pass in the "wrong" order; sort should reorder.
        result = _filter_and_sort([info, warning, critical], NOW)
        assert len(result) == 3
        assert result[0].message == "critical msg"
        assert result[1].message == "warning msg"
        assert result[2].message == "info msg"

    def test_unknown_severity_sorts_last(self):
        info = _make("info msg", severity="info")
        weird = _make("weird msg", severity="unknown")
        result = _filter_and_sort([weird, info], NOW)
        assert result[0].message == "info msg"
        assert result[1].message == "weird msg"

    def test_empty_input(self):
        assert _filter_and_sort([], NOW) == []

    def test_all_filtered_returns_empty(self):
        expired = _make(ends_at=NOW - timedelta(hours=1))
        future = _make(starts_at=NOW + timedelta(hours=1))
        assert _filter_and_sort([expired, future], NOW) == []
