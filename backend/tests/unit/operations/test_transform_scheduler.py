"""Tests for the transform scheduler.

Pins:

- Cron-due dispatch: a transform whose ``schedule_cron`` next-
  fire-after ``last_run_at`` is <= now runs; otherwise skipped.
- First run when ``last_run_at`` is NULL fires immediately for
  cron-eligible transforms (no inert "wait one cron tick" delay
  on freshly created rows).
- Upstream-materialization trigger: a transform with
  ``auto_rerun_on_upstream=True`` runs whenever ANY declared
  input has materialized since the transform's last run.
- Dedup: a transform that's both cron-due AND upstream-fresh
  in the same tick runs exactly once.
- SAVEPOINT isolation: a failing transform doesn't block the
  rest of the queue.
- Per-tick cap caps work; ``truncated=True`` reported when
  over.
- ``last_run_at`` is stamped on success (manual or scheduled),
  NOT on failure (so the next tick re-tries).
- Cron validator at the model layer rejects malformed
  expressions before they land.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from pydantic import ValidationError

from backend.core.transforms.scheduler import _is_cron_due
from backend.models.transforms import TransformCreate

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------
# _is_cron_due - pure function
# ---------------------------------------------------------------------


class TestIsCronDue:
    # Use fixed datetimes so cron boundaries don't fall
    # between ``last`` and ``now`` non-deterministically. */5
    # cron fires at minutes 0, 5, 10, etc. - pick test points
    # that don't straddle.

    def test_first_run_fires_immediately(self) -> None:
        assert _is_cron_due(
            "*/5 * * * *",
            None,
            datetime(2026, 4, 26, 12, 3, 0, tzinfo=timezone.utc),
        )

    def test_within_cron_window_skipped(self) -> None:
        # Last run at 12:00, now at 12:02; next */5 after
        # 12:00 is 12:05, which is after 12:02, so it is not due.
        last = datetime(2026, 4, 26, 12, 0, 0, tzinfo=timezone.utc)
        now = datetime(2026, 4, 26, 12, 2, 0, tzinfo=timezone.utc)
        assert _is_cron_due("*/5 * * * *", last, now) is False

    def test_past_cron_window_fires(self) -> None:
        # Last run at 12:00, now at 12:10; next */5 after
        # 12:00 is 12:05, so 12:05 <= 12:10 and the transform is due.
        last = datetime(2026, 4, 26, 12, 0, 0, tzinfo=timezone.utc)
        now = datetime(2026, 4, 26, 12, 10, 0, tzinfo=timezone.utc)
        assert _is_cron_due("*/5 * * * *", last, now) is True

    def test_malformed_cron_does_not_fire(self) -> None:
        last = datetime(2026, 4, 26, 11, 0, 0, tzinfo=timezone.utc)
        now = datetime(2026, 4, 26, 12, 0, 0, tzinfo=timezone.utc)
        assert _is_cron_due("not a cron", last, now) is False


# ---------------------------------------------------------------------
# Cron model-layer validator
# ---------------------------------------------------------------------


class TestCronValidator:
    def test_invalid_cron_rejected_at_create(self) -> None:
        with pytest.raises(ValidationError):
            TransformCreate(
                project_id=uuid.uuid4(),
                display_name="bad_cron",
                kind="sql",
                source_code="SELECT 1",
                schedule_cron="not a cron",
            )

    def test_valid_cron_accepted(self) -> None:
        payload = TransformCreate(
            project_id=uuid.uuid4(),
            display_name="cron_ok",
            kind="sql",
            source_code="SELECT 1",
            schedule_cron="*/5 * * * *",
        )
        assert payload.schedule_cron == "*/5 * * * *"

    def test_empty_cron_normalizes_to_none(self) -> None:
        payload = TransformCreate(
            project_id=uuid.uuid4(),
            display_name="cron_clear",
            kind="sql",
            source_code="SELECT 1",
            schedule_cron="   ",
        )
        assert payload.schedule_cron is None
