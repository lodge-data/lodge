from datetime import datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from backend.api.network.geo_temporal_contract import (
    GEO_REPLAY_MAX_WINDOW,
    require_geo_replay_window,
)

pytestmark = pytest.mark.unit


def test_replay_window_accepts_one_bounded_aware_interval() -> None:
    start = datetime(2026, 1, 1, tzinfo=timezone.utc)
    require_geo_replay_window(start, start + timedelta(days=366))


def test_replay_window_accepts_decades_of_valid_time() -> None:
    # A person map adopts its window from location history that starts in
    # 2010. A one-year cap turned that map blank: the client swallowed the 422
    # and reported that nobody had a location.
    require_geo_replay_window(
        datetime(2010, 1, 1, tzinfo=timezone.utc),
        datetime(2026, 9, 2, tzinfo=timezone.utc),
    )
    require_geo_replay_window(
        datetime(1926, 9, 2, tzinfo=timezone.utc),
        datetime(1926, 9, 2, tzinfo=timezone.utc) + GEO_REPLAY_MAX_WINDOW,
    )


@pytest.mark.parametrize(
    "start,end",
    [
        (datetime(2026, 1, 1), datetime(2026, 1, 2)),
        (
            datetime(2026, 1, 1, tzinfo=timezone.utc),
            datetime(2026, 1, 1, tzinfo=timezone.utc),
        ),
        (
            datetime(2026, 1, 2, tzinfo=timezone.utc),
            datetime(2026, 1, 1, tzinfo=timezone.utc),
        ),
        (
            datetime(1926, 1, 1, tzinfo=timezone.utc),
            datetime(2027, 1, 3, tzinfo=timezone.utc),
        ),
    ],
)
def test_replay_window_rejects_ambiguous_or_unbounded_intervals(
    start: datetime,
    end: datetime,
) -> None:
    with pytest.raises(HTTPException) as exc_info:
        require_geo_replay_window(start, end)
    assert exc_info.value.status_code == 422
