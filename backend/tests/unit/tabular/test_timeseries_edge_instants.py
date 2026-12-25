"""A per-observation edge is dated as an instant, not a day-long range."""

from datetime import datetime, timezone
from types import SimpleNamespace

from backend.modules.ontology.tabular_mapping.valid_time import time_series_edge_interval


def _validation(column="gamedate"):
    return SimpleNamespace(time_series_timestamp_column=column)


def test_a_dated_observation_becomes_an_instant_not_a_day_range():
    """Both bounds equal, so readers can tell a moment from a stint.

    An end-of-day "to" bound made every game appearance a one-day range, and a
    range is not an instant -- which is why a season of games rendered as bars.
    """
    start, end = time_series_edge_interval(_validation(), {"gamedate": "2022-03-17"})
    assert start == end
    assert start == datetime(2022, 3, 17, tzinfo=timezone.utc)


def test_a_datetime_observation_keeps_its_own_instant():
    observed = datetime(2022, 3, 17, 19, 30, tzinfo=timezone.utc)
    start, end = time_series_edge_interval(_validation(), {"gamedate": observed})
    assert start == end == observed


def test_a_bare_year_observation_collapses_to_one_instant():
    start, end = time_series_edge_interval(_validation(), {"gamedate": 2022})
    assert start == end
    assert start.year == 2022


def test_an_unparseable_cell_leaves_the_edge_undated():
    """TBD for an unplayed game must not fail the row."""
    assert time_series_edge_interval(_validation(), {"gamedate": "TBD"}) == (None, None)


def test_no_timestamp_column_leaves_the_edge_undated():
    assert time_series_edge_interval(_validation(None), {"gamedate": "2022-03-17"}) == (
        None,
        None,
    )
