from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.core.spatial.site_model_time import site_model_observed_at


def test_site_model_observation_time_normalizes_to_utc() -> None:
    represented = site_model_observed_at("2026-08-25T10:30:00-05:00")

    assert represented == datetime(2026, 8, 25, 15, 30, tzinfo=timezone.utc)


def test_site_model_observation_time_accepts_aware_datetime() -> None:
    represented = site_model_observed_at(
        datetime(2026, 8, 25, 10, 30, tzinfo=timezone(timedelta(hours=-5)))
    )

    assert represented == datetime(2026, 8, 25, 15, 30, tzinfo=timezone.utc)


@pytest.mark.parametrize("value", ["", "not-a-time", datetime(2026, 8, 25, 10, 30), 12])
def test_site_model_observation_time_rejects_unattested_values(value: object) -> None:
    with pytest.raises(ValueError, match="observation time"):
        site_model_observed_at(value)
