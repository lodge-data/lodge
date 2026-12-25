"""Active-work rows sort across tables that disagree about tzinfo."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from backend.modules.activity.active_work import _active, _utc


def test_naive_timestamp_is_read_as_utc() -> None:
    naive = datetime(2026, 9, 17, 21, 5, 0)
    assert _utc(naive) == datetime(2026, 9, 17, 21, 5, 0, tzinfo=timezone.utc)


def test_aware_timestamp_is_converted_not_relabelled() -> None:
    aware = datetime(2026, 9, 17, 21, 5, 0, tzinfo=timezone(timedelta(hours=-5)))
    assert _utc(aware) == datetime(2026, 9, 18, 2, 5, 0, tzinfo=timezone.utc)


def test_rows_from_naive_and_aware_tables_sort_together() -> None:
    """The regression: ``ontology_projection_runs`` stores ``updated_at`` naive
    while the other seven active-work tables store it ``timestamptz``. Sorting
    the combined list raised ``TypeError: can't compare offset-naive and
    offset-aware datetimes`` and the endpoint answered 500."""

    naive_projection_run = _active(
        id=uuid.uuid4(),
        kind="ontology_projection_run",
        label="Projection",
        status="running",
        at=datetime(2026, 9, 17, 21, 5, 0),
    )
    aware_pipeline_run = _active(
        id=uuid.uuid4(),
        kind="pipeline_run",
        label="Pipeline",
        status="running",
        at=datetime(2026, 9, 17, 21, 6, 0, tzinfo=timezone.utc),
    )

    ordered = sorted([naive_projection_run, aware_pipeline_run], key=lambda i: i.at, reverse=True)

    assert [item.kind for item in ordered] == ["pipeline_run", "ontology_projection_run"]
    assert all(item.at.tzinfo is not None for item in ordered)
