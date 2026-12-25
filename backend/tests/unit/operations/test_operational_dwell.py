"""Dwell is a band, not a duration.

These pin the two decisions that make it useful on a map: that the answer is
categorical, and that the thresholds belong to the STATE rather than to the
product. A single global scale would paint three days in ``in_transit`` -- a
shipment behaving exactly as intended -- the same as three days in
``quarantined``.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.modules.ontology.entity_types.operational_config_validation import (
    validate_operational_config,
)
from backend.modules.ontology.entity_types.validation import InvalidPropertyError
from backend.modules.ontology.operations.dwell import (
    DEFAULT_DWELL_THRESHOLDS_SECONDS,
    DWELL_BANDS,
    dwell_band,
    dwell_thresholds_for_state,
)

NOW = datetime(2026, 8, 10, 12, 0, tzinfo=timezone.utc)

FAST_STATE = {
    "name": "in_transit",
    "dwell_thresholds": {"steady": 3_600, "stale": 7_200, "stuck": 10_800},
}
SLOW_STATE = {"name": "quarantined"}
CONFIG = {"enabled": True, "states": [FAST_STATE, SLOW_STATE]}


def _at(**delta: float) -> datetime:
    return NOW - timedelta(**delta)


@pytest.mark.parametrize(
    ("minutes", "expected"),
    [
        (0, "fresh"),
        (59, "fresh"),
        (60, "steady"),
        (119, "steady"),
        (120, "stale"),
        (179, "stale"),
        (180, "stuck"),
        (10_000, "stuck"),
    ],
)
def test_each_band_begins_at_its_declared_edge(minutes: int, expected: str) -> None:
    thresholds = dwell_thresholds_for_state(CONFIG, "in_transit")
    assert dwell_band(_at(minutes=minutes), NOW, thresholds) == expected


def test_the_same_elapsed_time_reads_differently_per_state() -> None:
    """The whole reason thresholds are per state.

    Two hours is well past ``stale`` for a state that declared minutes, and
    barely anything for one that inherits a day-scale default. A single global
    scale cannot express that, and would have to be wrong about one of them.
    """

    two_hours_ago = _at(hours=2)
    fast = dwell_thresholds_for_state(CONFIG, "in_transit")
    slow = dwell_thresholds_for_state(CONFIG, "quarantined")

    assert dwell_band(two_hours_ago, NOW, fast) == "stale"
    assert dwell_band(two_hours_ago, NOW, slow) == "fresh"


def test_a_state_that_declares_nothing_inherits_the_defaults() -> None:
    assert dwell_thresholds_for_state(CONFIG, "quarantined") == (DEFAULT_DWELL_THRESHOLDS_SECONDS)
    assert dwell_thresholds_for_state(None, "anything") == (DEFAULT_DWELL_THRESHOLDS_SECONDS)
    # A state the config has never heard of is not an error: an operation or a
    # rule can move an object into a state that was later removed from the
    # declaration, and that object still has to be drawable.
    assert dwell_thresholds_for_state(CONFIG, "never_declared") == (
        DEFAULT_DWELL_THRESHOLDS_SECONDS
    )


def test_a_partial_declaration_keeps_the_defaults_for_the_rest() -> None:
    config = {"states": [{"name": "s", "dwell_thresholds": {"stuck": 60}}]}
    thresholds = dwell_thresholds_for_state(config, "s")
    assert thresholds["stuck"] == 60
    assert thresholds["steady"] == DEFAULT_DWELL_THRESHOLDS_SECONDS["steady"]


def test_a_missing_or_future_timestamp_reads_as_fresh() -> None:
    """Neither is an error worth putting on a map.

    Clock skew between the worker that wrote a transition and the reader
    rendering it puts a just-written row a few seconds in the future, and
    "this just happened" is the honest reading of that.
    """

    assert dwell_band(None, NOW) == "fresh"
    assert dwell_band(NOW + timedelta(hours=5), NOW) == "fresh"


def test_a_naive_timestamp_is_read_as_utc() -> None:
    # The column is timestamptz; it only loses its offset by passing through
    # something that dropped it, and guessing local time there would shift
    # every band by the reader's timezone.
    # Eight days: past the default ``stale`` edge of seven, short of ``stuck``
    # at thirty. Read as local time on a machine hours off UTC it would still
    # land in the same band, so the case is stated at an edge where a whole-day
    # offset could not hide the bug.
    naive = (NOW - timedelta(days=7, hours=1)).replace(tzinfo=None)
    assert dwell_band(naive, NOW) == "stale"
    assert dwell_band((NOW - timedelta(days=6, hours=23)).replace(tzinfo=None), NOW) == ("steady")


def test_the_band_vocabulary_is_ordered_weakest_first() -> None:
    # The renderer reads the ORDER -- a rim gets heavier and warmer along it --
    # so this is a contract, not a coincidence of declaration.
    assert DWELL_BANDS == ("fresh", "steady", "stale", "stuck")


class TestThresholdValidation:
    """Rejected at declaration time, where the operator can still fix it."""

    def test_a_well_formed_declaration_is_accepted(self) -> None:
        validate_operational_config(CONFIG)

    def test_fresh_cannot_be_given_an_edge(self) -> None:
        # ``fresh`` is the band BELOW the first edge. Giving it one would be
        # two ways to say the same thing, and a chance for them to disagree.
        with pytest.raises(InvalidPropertyError):
            validate_operational_config(
                {"enabled": True, "states": [{"name": "a", "dwell_thresholds": {"fresh": 1}}]}
            )

    def test_edges_must_not_run_backwards(self) -> None:
        # Otherwise an object reads as ``stuck`` before it ever read as
        # ``stale``, which is not a threshold anyone meant to declare.
        with pytest.raises(InvalidPropertyError):
            validate_operational_config(
                {
                    "enabled": True,
                    "states": [{"name": "a", "dwell_thresholds": {"steady": 100, "stale": 50}}],
                }
            )

    @pytest.mark.parametrize("value", [-1, True, "3600", 1.5, None])
    def test_an_edge_must_be_a_count_of_seconds(self, value: object) -> None:
        with pytest.raises(InvalidPropertyError):
            validate_operational_config(
                {
                    "enabled": True,
                    "states": [{"name": "a", "dwell_thresholds": {"steady": value}}],
                }
            )

    def test_an_unknown_band_is_refused_rather_than_ignored(self) -> None:
        # Silently dropping it would leave an operator believing they had
        # configured something.
        with pytest.raises(InvalidPropertyError):
            validate_operational_config(
                {
                    "enabled": True,
                    "states": [{"name": "a", "dwell_thresholds": {"ancient": 10}}],
                }
            )
