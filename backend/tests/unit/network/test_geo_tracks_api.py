from __future__ import annotations

import uuid
from datetime import datetime, timezone

from backend.api.network.geo import router as geo_router
from backend.api.network.geo_track_payloads import track_payload
from backend.api.network.geo_tracks import (
    GEO_TRACK_ENTITY_CAP,
    _track_region_intervals,
)
from backend.api.network.geo_tracks import (
    router as geo_tracks_router,
)
from backend.modules.ontology.timeseries.track import (
    EntityTrack,
    TrackPath,
    TrackPoint,
    TrackSegment,
)


def test_geo_router_includes_tracks_route_once() -> None:
    child_matches = [
        route
        for route in geo_tracks_router.routes
        if getattr(route, "path", None) == "/geo/tracks"
        and "POST" in getattr(route, "methods", set())
    ]
    mounted_matches = [
        route
        for route in geo_router.routes
        # FastAPI either keeps the included router as one entry or copies its routes.
        if getattr(route, "original_router", None) is geo_tracks_router
        or (
            getattr(route, "path", "").endswith("/geo/tracks")
            and "POST" in getattr(route, "methods", set())
        )
    ]

    assert len(child_matches) == 1
    assert len(mounted_matches) == 1


def test_geo_router_includes_space_time_search_route_once() -> None:
    matches = [
        route
        for route in geo_tracks_router.routes
        if getattr(route, "path", None) == "/geo/space-time-search"
        and "POST" in getattr(route, "methods", set())
    ]

    assert len(matches) == 1


def test_geo_router_includes_space_time_search_control_routes() -> None:
    paths = {
        (getattr(route, "path", None), tuple(sorted(getattr(route, "methods", set()))))
        for route in geo_tracks_router.routes
    }

    assert ("/geo/space-time-search/{run_id}", ("GET",)) in paths
    assert ("/geo/space-time-search/{run_id}/cancel", ("POST",)) in paths


def test_track_payload_preserves_complete_observations_and_supplied_path() -> None:
    entity_id = uuid.uuid4()
    datatable_id = uuid.uuid4()
    start = datetime(2026, 8, 11, 10, 0, tzinfo=timezone.utc)
    end = datetime(2026, 8, 11, 10, 5, tzinfo=timezone.utc)
    track = EntityTrack(
        entity_id=entity_id,
        entity_type="vehicle",
        status="ok",
        granularity="raw",
        start=start,
        end=end,
        point_count=2,
        point_budget=10_000,
        suggested_granularity=None,
        segments=[
            TrackSegment(
                datatable_id=datatable_id,
                identity_filter_key="truck-7",
                points=[
                    TrackPoint(timestamp=start, lon=-89.4, lat=43.0),
                    TrackPoint(timestamp=end, lon=-89.3, lat=43.1),
                ],
                paths=[
                    TrackPath(
                        provenance="supplied",
                        start=start,
                        end=end,
                        coordinates=[(-89.4, 43.0), (-89.35, 43.06), (-89.3, 43.1)],
                    )
                ],
                out_of_range_points=3,
            )
        ],
    )

    assert track_payload(track) == {
        "entity_id": str(entity_id),
        "entity_type": "vehicle",
        "status": "ok",
        "granularity": "raw",
        "point_count": 2,
        "point_budget": 10_000,
        "suggested_granularity": None,
        "segments": [
            {
                "datatable_id": str(datatable_id),
                "source_kind": "datatable",
                "source_id": str(datatable_id),
                "identity_filter_key": "truck-7",
                "out_of_range_points": 3,
                "unpaired_points": 0,
                "points": [[start, -89.4, 43.0], [end, -89.3, 43.1]],
                "validity_points": [],
                "paths": [
                    {
                        "provenance": "supplied",
                        "start": start,
                        "end": end,
                        "coordinates": [[-89.4, 43.0], [-89.35, 43.06], [-89.3, 43.1]],
                    }
                ],
            }
        ],
    }
    assert GEO_TRACK_ENTITY_CAP == 200


def test_track_region_intervals_reports_observed_visit_and_focus() -> None:
    from shapely.geometry import box

    start = datetime(2026, 8, 11, 10, 0, tzinfo=timezone.utc)
    inside = datetime(2026, 8, 11, 10, 1, tzinfo=timezone.utc)
    end = datetime(2026, 8, 11, 10, 2, tzinfo=timezone.utc)
    track = _track_with_points(
        [
            TrackPoint(timestamp=start, lon=-88.2, lat=41.8),
            TrackPoint(timestamp=inside, lon=-87.7, lat=41.9),
            TrackPoint(timestamp=end, lon=-87.4, lat=42.0),
        ]
    )

    assert _track_region_intervals(track, box(-87.8, 41.85, -87.6, 41.95)) == [
        {
            "start": start,
            "end": end,
            "inside_observations": 1,
            "precision": "observed",
            "focus": {"longitude": -87.7, "latitude": 41.9},
        }
    ]


def test_track_region_intervals_labels_crossing_without_observation() -> None:
    from shapely.geometry import box

    start = datetime(2026, 8, 11, 10, 0, tzinfo=timezone.utc)
    end = datetime(2026, 8, 11, 10, 1, tzinfo=timezone.utc)
    track = _track_with_points(
        [
            TrackPoint(timestamp=start, lon=-88.0, lat=41.9),
            TrackPoint(timestamp=end, lon=-87.5, lat=41.9),
        ]
    )

    intervals = _track_region_intervals(track, box(-87.8, 41.85, -87.7, 41.95))

    assert intervals[0]["precision"] == "bracketed_crossing"
    assert intervals[0]["inside_observations"] == 0
    assert intervals[0]["start"] == start
    assert intervals[0]["end"] == end
    assert intervals[0]["focus"]["latitude"] == 41.9
    assert -87.8 <= intervals[0]["focus"]["longitude"] <= -87.7


def _track_with_points(points: list[TrackPoint]) -> EntityTrack:
    return EntityTrack(
        entity_id=uuid.uuid4(),
        entity_type="vehicle",
        status="ok",
        granularity="raw",
        start=points[0].timestamp,
        end=points[-1].timestamp,
        point_count=len(points),
        point_budget=10_000,
        suggested_granularity=None,
        segments=[
            TrackSegment(
                datatable_id=uuid.uuid4(),
                identity_filter_key="search-demo",
                points=points,
                paths=[],
                out_of_range_points=0,
            )
        ],
    )
