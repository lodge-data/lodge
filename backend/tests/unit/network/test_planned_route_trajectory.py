from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.modules.ontology.route_planning.trajectory import (
    PlannedTrajectoryError,
    planned_trajectory,
)

START = datetime(2026, 8, 14, 14, 0, tzinfo=timezone.utc)


def _route() -> dict:
    return {
        "road_backed": True,
        "provider": "OSRM",
        "operation_run_id": "run-7",
        "scheduled_start_at": START.isoformat(),
        "scheduled_end_at": (START + timedelta(hours=1)).isoformat(),
        "geometry": {
            "type": "LineString",
            "coordinates": [
                [-87.90, 42.90],
                [-87.91, 42.91],
                [-87.92, 42.92],
                [-87.93, 42.93],
                [-87.94, 42.94],
            ],
        },
        "stops": [
            {
                "location": [-87.92, 42.92],
                "arrival_at": (START + timedelta(minutes=20)).isoformat(),
                "departure_at": (START + timedelta(minutes=35)).isoformat(),
            }
        ],
    }


def test_planned_trajectory_uses_road_vertices_and_holds_during_service() -> None:
    trajectory = planned_trajectory(
        _route(),
        window_start=START,
        window_end=START + timedelta(hours=1),
    )

    assert trajectory is not None
    assert trajectory.provider == "OSRM"
    assert [(point.lon, point.lat) for point in trajectory.points] == [
        (-87.9, 42.9),
        (-87.91, 42.91),
        (-87.92, 42.92),
        (-87.92, 42.92),
        (-87.93, 42.93),
        (-87.94, 42.94),
    ]
    stop_points = [point for point in trajectory.points if point.lon == -87.92]
    assert [point.timestamp for point in stop_points] == [
        START + timedelta(minutes=20),
        START + timedelta(minutes=35),
    ]


def test_planned_trajectory_clips_to_replay_window_with_interpolation() -> None:
    trajectory = planned_trajectory(
        _route(),
        window_start=START + timedelta(minutes=10),
        window_end=START + timedelta(minutes=45),
    )

    assert trajectory is not None
    assert trajectory.points[0].timestamp == START + timedelta(minutes=10)
    assert trajectory.points[-1].timestamp == START + timedelta(minutes=45)
    assert trajectory.points[0].lon == pytest.approx(-87.91)
    assert trajectory.points[-1].lon == pytest.approx(-87.928)


def test_planned_trajectory_refuses_non_road_and_unprovenanced_geometry() -> None:
    assert (
        planned_trajectory(
            {**_route(), "road_backed": False},
            window_start=START,
            window_end=START + timedelta(hours=1),
        )
        is None
    )
    with pytest.raises(PlannedTrajectoryError, match="provider provenance"):
        planned_trajectory(
            {**_route(), "provider": ""},
            window_start=START,
            window_end=START + timedelta(hours=1),
        )


def test_planned_trajectory_is_absent_outside_schedule() -> None:
    assert (
        planned_trajectory(
            _route(),
            window_start=START - timedelta(hours=2),
            window_end=START - timedelta(hours=1),
        )
        is None
    )
