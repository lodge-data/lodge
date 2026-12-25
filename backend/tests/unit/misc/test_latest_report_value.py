"""Values that hold at once all hold, on the shadow and on the snapshot read alike."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest

from backend.models.knowledge.entity_timeseries_observations import (
    EntityTimeSeriesObservation,
)
from backend.modules.ontology.timeseries.native_geo_series import latest_report_value
from backend.modules.ontology.timeseries.snapshot import _direct_snapshot

pytestmark = pytest.mark.unit
UTC = timezone.utc
STARTED = datetime(2024, 1, 1, tzinfo=UTC)


def _row(
    value: object,
    *,
    valid_from: datetime | None = STARTED,
    valid_to: datetime | None = None,
    observed_at: datetime = datetime(2026, 9, 1, tzinfo=UTC),
) -> EntityTimeSeriesObservation:
    return EntityTimeSeriesObservation(
        entity_id=uuid.uuid4(),
        property_name="occupation_category",
        observed_at=observed_at,
        valid_from=valid_from,
        valid_to=valid_to,
        value=value,
        value_type="string",
    )


def test_one_report_with_several_values_holds_them_all() -> None:
    rows = [_row("Student"), _row("Athlete"), _row("Athlete")]
    assert latest_report_value(rows) == ["Athlete", "Student"]


def test_a_single_value_stays_a_scalar() -> None:
    assert latest_report_value([_row("Coach")]) == "Coach"


def test_a_later_report_of_the_instant_supersedes_the_earlier_one() -> None:
    rows = [
        _row("Analyst", observed_at=datetime(2026, 9, 1, tzinfo=UTC)),
        _row("Director", observed_at=datetime(2026, 9, 5, tzinfo=UTC)),
    ]
    assert latest_report_value(rows) == "Director"


def test_the_snapshot_read_returns_every_value_that_holds_at_once() -> None:
    as_of = datetime(2026, 10, 1, tzinfo=UTC)
    rows = [
        _row("Business and professional services", valid_from=datetime(2020, 1, 1, tzinfo=UTC)),
        _row("Athlete"),
        _row("Student"),
    ]
    snapshot = _direct_snapshot(rows, as_of=as_of)
    assert snapshot is not None
    assert snapshot.value == ["Athlete", "Student"]
    assert snapshot.observed_at == STARTED


def test_the_snapshot_read_skips_a_value_that_has_ended() -> None:
    as_of = datetime(2026, 10, 1, tzinfo=UTC)
    rows = [
        _row("Coach", valid_from=datetime(2020, 1, 1, tzinfo=UTC)),
        _row("Athlete", valid_to=datetime(2025, 1, 1, tzinfo=UTC)),
    ]
    snapshot = _direct_snapshot(rows, as_of=as_of)
    assert snapshot is not None and snapshot.value == "Coach"
