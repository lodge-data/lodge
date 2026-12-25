from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backend.modules.ontology.route_planning import (
    OsrmRoadProvider,
    PlanRequest,
    PlanResource,
    PlanStop,
    RoadRoute,
    plan_routes,
)
from backend.modules.ontology.route_planning.service import RoutePlanningError


class FakeRoadProvider:
    name = "test roads"

    def duration_matrix(self, points: list[tuple[float, float]]) -> list[list[float]]:
        return [
            [abs(index - other) * 300.0 for other in range(len(points))]
            for index in range(len(points))
        ]

    def route(self, points: list[tuple[float, float]]) -> RoadRoute:
        return RoadRoute(
            distance_meters=len(points) * 1_000,
            duration_seconds=len(points) * 300,
            geometry={
                "type": "LineString",
                "coordinates": [[longitude, latitude] for latitude, longitude in points],
            },
            provider_payload={"code": "Ok", "waypoints": []},
        )


def _resource(*, capacity: float = 10, territory: str = "north") -> PlanResource:
    start = datetime(2026, 8, 13, 13, tzinfo=timezone.utc)
    return PlanResource(
        id="vehicle-1",
        name="Service vehicle",
        start_latitude=43,
        start_longitude=-88,
        end_latitude=43,
        end_longitude=-88,
        capacity=capacity,
        shift_start=start,
        shift_end=start + timedelta(hours=8),
        territory=territory,
        skills=frozenset({"alcohol_delivery"}),
    )


def test_plan_routes_enforces_constraints_and_preserves_road_geometry() -> None:
    request = PlanRequest(
        profile="delivery",
        resources=(_resource(),),
        stops=(
            PlanStop(
                id="urgent",
                name="Priority account",
                latitude=43.1,
                longitude=-88.1,
                demand=4,
                priority=10,
                territory="north",
                required_skills=frozenset({"alcohol_delivery"}),
            ),
            PlanStop(
                id="too-large",
                name="Capacity violation",
                latitude=43.2,
                longitude=-88.2,
                demand=8,
                priority=2,
                territory="north",
            ),
            PlanStop(
                id="wrong-territory",
                name="Wrong territory",
                latitude=43.3,
                longitude=-88.3,
                demand=1,
                priority=1,
                territory="south",
            ),
        ),
    )

    plan = plan_routes(request, FakeRoadProvider())

    assert plan.provider == "test roads"
    assert plan.inputs["resources"][0]["id"] == "vehicle-1"
    assert plan.inputs["stops"][0]["location"] == [-88.1, 43.1]
    route = plan.routes[0]
    assert [stop["id"] for stop in route["stops"]] == ["urgent"]
    assert route["stops"][0]["location"] == [-88.1, 43.1]
    assert route["stops"][0]["sequence"] == 1
    assert route["stops"][0]["arrival_at"] == "2026-08-13T13:05:00+00:00"
    assert route["stops"][0]["departure_at"] == "2026-08-13T13:20:00+00:00"
    assert route["stops"][0]["service_minutes"] == 15
    assert route["scheduled_start_at"] == "2026-08-13T13:00:00+00:00"
    assert route["scheduled_end_at"] == "2026-08-13T13:35:00+00:00"
    assert route["road_backed"] is True
    assert route["geometry"]["type"] == "LineString"
    reasons = {row["stop_id"]: row["reason"] for row in plan.unassigned}
    assert reasons == {
        "too-large": "capacity exceeded",
        "wrong-territory": "outside assigned territory",
    }


def test_plan_routes_rejects_invalid_or_oversized_requests() -> None:
    with pytest.raises(RoutePlanningError, match="profile"):
        plan_routes(
            PlanRequest(
                profile="air",
                resources=(_resource(),),
                stops=(PlanStop(id="one", name="One", latitude=43, longitude=-88),),
            ),
            FakeRoadProvider(),
        )

    stops = tuple(
        PlanStop(id=str(index), name=str(index), latitude=43, longitude=-88) for index in range(79)
    )
    with pytest.raises(RoutePlanningError, match="80-location"):
        plan_routes(
            PlanRequest(profile="sales", resources=(_resource(),), stops=stops),
            FakeRoadProvider(),
        )

    with pytest.raises(RoutePlanningError, match="coordinates"):
        plan_routes(
            PlanRequest(
                profile="sales",
                resources=(_resource(),),
                stops=(PlanStop(id="bad", name="Bad", latitude=float("nan"), longitude=-88),),
            ),
            FakeRoadProvider(),
        )

    duplicate = PlanStop(id="duplicate", name="Duplicate", latitude=43, longitude=-88)
    with pytest.raises(RoutePlanningError, match="unique"):
        plan_routes(
            PlanRequest(profile="sales", resources=(_resource(),), stops=(duplicate, duplicate)),
            FakeRoadProvider(),
        )


@pytest.mark.parametrize(
    "url",
    (
        "http://router.example.com",
        "https://user:secret@router.example.com",
        "https://router.example.com?token=secret",
        "https://router.example.com#internal",
    ),
)
def test_osrm_provider_rejects_unsafe_deployment_endpoints(url: str) -> None:
    with pytest.raises(RoutePlanningError):
        OsrmRoadProvider(base_url=url)
