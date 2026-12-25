"""Co-visibility windows close when a pair stops sharing a frame.

The interval must be the stretch both objects were actually in view. One long
edge per session would assert they were side by side across gaps in which
nothing was looking at them, which is a claim the sensor never made.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from backend.modules.ontology.hive.covisibility import track_covisibility

T0 = datetime(2026, 8, 20, 3, 0, 0, tzinfo=timezone.utc)


def _at(seconds: int) -> datetime:
    return T0 + timedelta(seconds=seconds)


def test_a_pair_in_frame_opens_one_window():
    open_windows: dict = {}
    closed: list = []
    track_covisibility(open_windows, closed, "cam", [("cup-1", _at(0)), ("chair-2", _at(0))])
    assert len(open_windows) == 1
    assert closed == []


def test_the_window_extends_while_both_stay():
    open_windows: dict = {}
    closed: list = []
    for second in (0, 1, 2):
        track_covisibility(
            open_windows, closed, "cam", [("cup-1", _at(second)), ("chair-2", _at(second))]
        )
    assert closed == []
    (first_seen, last_seen) = next(iter(open_windows.values()))
    assert first_seen == _at(0)
    assert last_seen == _at(2)


def test_the_window_closes_when_one_leaves():
    open_windows: dict = {}
    closed: list = []
    track_covisibility(open_windows, closed, "cam", [("cup-1", _at(0)), ("chair-2", _at(0))])
    track_covisibility(open_windows, closed, "cam", [("cup-1", _at(5))])
    assert open_windows == {}
    assert len(closed) == 1
    assert closed[0].first_seen == _at(0)
    assert closed[0].last_seen == _at(0), "the edge outlived the pair being in view"


def test_reappearing_opens_a_second_window_not_one_long_one():
    open_windows: dict = {}
    closed: list = []
    track_covisibility(open_windows, closed, "cam", [("cup-1", _at(0)), ("chair-2", _at(0))])
    track_covisibility(open_windows, closed, "cam", [("cup-1", _at(5))])
    track_covisibility(open_windows, closed, "cam", [("cup-1", _at(9)), ("chair-2", _at(9))])
    assert len(closed) == 1
    assert len(open_windows) == 1
    assert next(iter(open_windows.values()))[0] == _at(9), (
        "the second sighting reopened the first window instead of starting a new one, "
        "which would claim the pair was together during the gap"
    )


def test_three_objects_make_a_window_per_pair():
    open_windows: dict = {}
    closed: list = []
    track_covisibility(
        open_windows,
        closed,
        "cam",
        [("cup-1", _at(0)), ("chair-2", _at(0)), ("person-3", _at(0))],
    )
    assert len(open_windows) == 3


def test_a_lone_object_makes_no_window():
    open_windows: dict = {}
    closed: list = []
    track_covisibility(open_windows, closed, "cam", [("cup-1", _at(0))])
    assert open_windows == {}
    assert closed == []


def test_one_observer_leaving_does_not_close_anothers_windows():
    # Each device sees its own frame; a pair leaving one camera says nothing
    # about whether they are still together in front of another.
    open_windows: dict = {}
    closed: list = []
    track_covisibility(open_windows, closed, "cam-a", [("cup-1", _at(0)), ("chair-2", _at(0))])
    track_covisibility(open_windows, closed, "cam-b", [("cup-1", _at(1)), ("chair-2", _at(1))])
    track_covisibility(open_windows, closed, "cam-b", [("cup-1", _at(2))])
    assert len(closed) == 1
    assert closed[0].observer == "cam-b"
    assert any(key[0] == "cam-a" for key in open_windows), "cam-a's window was closed by cam-b"
