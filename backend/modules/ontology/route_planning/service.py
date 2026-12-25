"""Road-aware constrained route allocation with auditable provider output."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from math import isfinite
from typing import Any, Protocol, TypedDict
from urllib.parse import quote, urlparse

import httpx

from backend.config import settings

MAX_PLAN_LOCATIONS = 80


class RoutePlanningError(ValueError):
    """A route request is invalid or cannot be resolved by the road provider."""


@dataclass(frozen=True)
class PlanStop:
    id: str
    name: str
    latitude: float
    longitude: float
    demand: float = 0
    priority: float = 1
    service_minutes: int = 15
    window_start: datetime | None = None
    window_end: datetime | None = None
    territory: str | None = None
    required_skills: frozenset[str] = frozenset()


@dataclass(frozen=True)
class PlanResource:
    id: str
    name: str
    start_latitude: float
    start_longitude: float
    end_latitude: float
    end_longitude: float
    capacity: float
    shift_start: datetime
    shift_end: datetime
    territory: str | None = None
    skills: frozenset[str] = frozenset()


@dataclass(frozen=True)
class PlanRequest:
    profile: str
    resources: tuple[PlanResource, ...]
    stops: tuple[PlanStop, ...]
    objective: str = "priority_then_drive_time"


@dataclass(frozen=True)
class RoadRoute:
    distance_meters: float
    duration_seconds: float
    geometry: dict[str, Any]
    provider_payload: dict[str, Any]


@dataclass(frozen=True)
class RoutePlan:
    profile: str
    objective: str
    algorithm: str
    provider: str
    generated_at: str
    inputs: dict[str, Any]
    routes: tuple[dict[str, Any], ...]
    unassigned: tuple[dict[str, str], ...]
    assumptions: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class RoadProvider(Protocol):
    name: str

    def duration_matrix(self, points: list[tuple[float, float]]) -> list[list[float]]: ...

    def route(self, points: list[tuple[float, float]]) -> RoadRoute: ...


class _RouteSchedule(TypedDict):
    resource: PlanResource
    stop_indexes: list[int]
    stops: list[dict[str, Any]]
    load: float
    clock: datetime
    at: int


class OsrmRoadProvider:
    """OSRM client whose endpoint comes only from validated deployment config."""

    name = "OSRM"

    def __init__(self, base_url: str | None = None, timeout_seconds: float | None = None):
        self.base_url = (base_url or settings.route_planner_osrm_url).rstrip("/")
        self.timeout_seconds = timeout_seconds or settings.route_planner_timeout_seconds
        parsed = urlparse(self.base_url)
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise RoutePlanningError("OSRM endpoint must be an absolute HTTP(S) URL")
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise RoutePlanningError("OSRM endpoint cannot contain credentials, query, or fragment")
        if parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
            raise RoutePlanningError("non-local OSRM endpoints must use HTTPS")

    @staticmethod
    def _coordinates(points: list[tuple[float, float]]) -> str:
        return ";".join(f"{lon:.7f},{lat:.7f}" for lat, lon in points)

    def _get(self, path: str, params: dict[str, str]) -> dict[str, Any]:
        try:
            with httpx.Client(timeout=self.timeout_seconds, trust_env=False) as client:
                response = client.get(f"{self.base_url}/{path}", params=params)
                response.raise_for_status()
        except httpx.HTTPError as exc:
            raise RoutePlanningError(f"road provider request failed: {exc}") from exc
        try:
            payload = response.json()
        except ValueError as exc:
            raise RoutePlanningError("road provider returned invalid JSON") from exc
        if not isinstance(payload, dict):
            raise RoutePlanningError("road provider returned an invalid response")
        if payload.get("code") != "Ok":
            raise RoutePlanningError(
                f"road provider rejected request: {payload.get('message', 'unknown error')}"
            )
        return payload

    def duration_matrix(self, points: list[tuple[float, float]]) -> list[list[float]]:
        payload = self._get(
            f"table/v1/driving/{quote(self._coordinates(points), safe=';,.-')}",
            {"annotations": "duration"},
        )
        matrix = payload.get("durations")
        if not isinstance(matrix, list) or len(matrix) != len(points):
            raise RoutePlanningError("road provider returned an incomplete duration matrix")
        result: list[list[float]] = []
        for row in matrix:
            if not isinstance(row, list) or len(row) != len(points) or any(v is None for v in row):
                raise RoutePlanningError("one or more locations are unreachable by road")
            converted = [float(value) for value in row]
            if any(not isfinite(value) or value < 0 for value in converted):
                raise RoutePlanningError("road provider returned invalid travel times")
            result.append(converted)
        return result

    def route(self, points: list[tuple[float, float]]) -> RoadRoute:
        payload = self._get(
            f"route/v1/driving/{quote(self._coordinates(points), safe=';,.-')}",
            {"overview": "full", "geometries": "geojson", "steps": "false"},
        )
        routes = payload.get("routes")
        if not isinstance(routes, list) or not routes:
            raise RoutePlanningError("road provider returned no route")
        route = routes[0]
        geometry = route.get("geometry")
        if not isinstance(geometry, dict) or geometry.get("type") != "LineString":
            raise RoutePlanningError("road provider returned invalid route geometry")
        try:
            distance_meters = float(route["distance"])
            duration_seconds = float(route["duration"])
        except (KeyError, TypeError, ValueError) as exc:
            raise RoutePlanningError("road provider returned invalid route metrics") from exc
        coordinates = geometry.get("coordinates")
        if (
            not isinstance(coordinates, list)
            or len(coordinates) < 2
            or any(
                not isinstance(point, list)
                or len(point) < 2
                or not all(
                    isinstance(value, (int, float)) and isfinite(value) for value in point[:2]
                )
                for point in coordinates
            )
            or not isfinite(distance_meters)
            or distance_meters < 0
            or not isfinite(duration_seconds)
            or duration_seconds < 0
        ):
            raise RoutePlanningError("road provider returned invalid route data")
        return RoadRoute(
            distance_meters=distance_meters,
            duration_seconds=duration_seconds,
            geometry=geometry,
            provider_payload={"code": payload["code"], "waypoints": payload.get("waypoints", [])},
        )


def _validate(request: PlanRequest) -> None:
    if request.profile not in {"delivery", "sales"}:
        raise RoutePlanningError("profile must be delivery or sales")
    count = len(request.resources) * 2 + len(request.stops)
    if not request.resources or not request.stops:
        raise RoutePlanningError("at least one resource and one stop are required")
    if count > MAX_PLAN_LOCATIONS:
        raise RoutePlanningError(f"route plan exceeds the {MAX_PLAN_LOCATIONS}-location limit")
    resource_ids = [resource.id for resource in request.resources]
    stop_ids = [stop.id for stop in request.stops]
    if len(resource_ids) != len(set(resource_ids)) or len(stop_ids) != len(set(stop_ids)):
        raise RoutePlanningError("resource and stop IDs must be unique")
    for resource in request.resources:
        if (
            resource.shift_end <= resource.shift_start
            or not isfinite(resource.capacity)
            or resource.capacity < 0
        ):
            raise RoutePlanningError(f"resource {resource.name} has invalid shift or capacity")
        _validate_point(resource.name, resource.start_latitude, resource.start_longitude)
        _validate_point(resource.name, resource.end_latitude, resource.end_longitude)
    for stop in request.stops:
        if (
            not isfinite(stop.demand)
            or stop.demand < 0
            or not isfinite(stop.priority)
            or stop.priority <= 0
            or stop.service_minutes < 0
        ):
            raise RoutePlanningError(f"stop {stop.name} has invalid demand or service time")
        _validate_point(stop.name, stop.latitude, stop.longitude)
        if stop.window_start and stop.window_end and stop.window_end <= stop.window_start:
            raise RoutePlanningError(f"stop {stop.name} has an invalid time window")


def _validate_point(name: str, latitude: float, longitude: float) -> None:
    if (
        not isfinite(latitude)
        or not isfinite(longitude)
        or not -90 <= latitude <= 90
        or not -180 <= longitude <= 180
    ):
        raise RoutePlanningError(f"location {name} has invalid coordinates")


def _compatible(resource: PlanResource, stop: PlanStop) -> str | None:
    if stop.required_skills - resource.skills:
        return "resource lacks required skills"
    if stop.territory and resource.territory and stop.territory != resource.territory:
        return "outside assigned territory"
    return None


def _instant_json(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _request_snapshot(request: PlanRequest) -> dict[str, Any]:
    """Return the complete, JSON-safe inputs used to produce a plan."""
    return {
        "profile": request.profile,
        "objective": request.objective,
        "resources": [
            {
                "id": resource.id,
                "name": resource.name,
                "start": [resource.start_longitude, resource.start_latitude],
                "end": [resource.end_longitude, resource.end_latitude],
                "capacity": resource.capacity,
                "shift_start": resource.shift_start.isoformat(),
                "shift_end": resource.shift_end.isoformat(),
                "territory": resource.territory,
                "skills": sorted(resource.skills),
            }
            for resource in request.resources
        ],
        "stops": [
            {
                "id": stop.id,
                "name": stop.name,
                "location": [stop.longitude, stop.latitude],
                "demand": stop.demand,
                "priority": stop.priority,
                "service_minutes": stop.service_minutes,
                "window_start": _instant_json(stop.window_start),
                "window_end": _instant_json(stop.window_end),
                "territory": stop.territory,
                "required_skills": sorted(stop.required_skills),
            }
            for stop in request.stops
        ],
    }


def plan_routes(
    request: PlanRequest,
    provider: RoadProvider | None = None,
    *,
    cancel_check: Callable[[], None] | None = None,
) -> RoutePlan:
    """Allocate stops and resolve every accepted leg onto the road network."""
    _validate(request)
    road = provider or OsrmRoadProvider()
    points = [
        *((resource.start_latitude, resource.start_longitude) for resource in request.resources),
        *((stop.latitude, stop.longitude) for stop in request.stops),
        *((resource.end_latitude, resource.end_longitude) for resource in request.resources),
    ]
    if cancel_check:
        cancel_check()
    matrix = road.duration_matrix(points)
    resource_count = len(request.resources)
    stop_offset = resource_count
    end_offset = resource_count + len(request.stops)
    schedules: list[_RouteSchedule] = [
        {
            "resource": resource,
            "stop_indexes": [],
            "stops": [],
            "load": 0.0,
            "clock": resource.shift_start,
            "at": index,
        }
        for index, resource in enumerate(request.resources)
    ]
    unassigned: list[dict[str, str]] = []

    ordered = sorted(
        enumerate(request.stops),
        key=lambda item: (
            -item[1].priority,
            item[1].window_end or datetime.max.replace(tzinfo=timezone.utc),
            item[1].id,
        ),
    )
    for stop_index, stop in ordered:
        candidates: list[tuple[float, int, datetime, datetime]] = []
        rejected: list[str] = []
        for schedule_index, schedule in enumerate(schedules):
            resource = schedule["resource"]
            reason = _compatible(resource, stop)
            if reason:
                rejected.append(reason)
                continue
            if schedule["load"] + stop.demand > resource.capacity:
                rejected.append("capacity exceeded")
                continue
            arrival = schedule["clock"] + timedelta(
                seconds=matrix[schedule["at"]][stop_offset + stop_index]
            )
            if stop.window_start and arrival < stop.window_start:
                arrival = stop.window_start
            departure = arrival + timedelta(minutes=stop.service_minutes)
            finish = departure + timedelta(
                seconds=matrix[stop_offset + stop_index][end_offset + schedule_index]
            )
            if (stop.window_end and arrival > stop.window_end) or finish > resource.shift_end:
                rejected.append("time window or shift would be missed")
                continue
            score = matrix[schedule["at"]][stop_offset + stop_index] / max(stop.priority, 0.01)
            candidates.append((score, schedule_index, arrival, departure))
        if not candidates:
            unassigned.append(
                {
                    "stop_id": stop.id,
                    "stop_name": stop.name,
                    "reason": min(rejected, default="no feasible resource"),
                }
            )
            continue
        _, schedule_index, arrival, departure = min(candidates)
        schedule = schedules[schedule_index]
        schedule["stop_indexes"].append(stop_index)
        schedule["stops"].append(
            {
                "id": stop.id,
                "name": stop.name,
                "location": [stop.longitude, stop.latitude],
                "sequence": len(schedule["stops"]) + 1,
                "arrival_at": arrival.isoformat(),
                "departure_at": departure.isoformat(),
                "service_minutes": stop.service_minutes,
                "demand": stop.demand,
            }
        )
        schedule["load"] += stop.demand
        schedule["clock"] = departure
        schedule["at"] = stop_offset + stop_index

    routes: list[dict[str, Any]] = []
    for schedule_index, schedule in enumerate(schedules):
        resource = schedule["resource"]
        indexes = schedule["stop_indexes"]
        if not indexes:
            continue
        route_points = [(resource.start_latitude, resource.start_longitude)]
        route_points.extend(
            (request.stops[index].latitude, request.stops[index].longitude) for index in indexes
        )
        route_points.append((resource.end_latitude, resource.end_longitude))
        if cancel_check:
            cancel_check()
        resolved = road.route(route_points)
        scheduled_end = schedule["clock"] + timedelta(
            seconds=matrix[schedule["at"]][end_offset + schedule_index]
        )
        routes.append(
            {
                "resource": {"id": resource.id, "name": resource.name},
                "stops": schedule["stops"],
                "load": schedule["load"],
                "capacity": resource.capacity,
                "scheduled_start_at": resource.shift_start.isoformat(),
                "scheduled_end_at": scheduled_end.isoformat(),
                "distance_meters": resolved.distance_meters,
                "duration_seconds": resolved.duration_seconds,
                "geometry": resolved.geometry,
                "road_backed": True,
                "provider_payload": resolved.provider_payload,
            }
        )
    return RoutePlan(
        profile=request.profile,
        objective=request.objective,
        algorithm="priority-weighted constrained nearest append v1",
        provider=road.name,
        generated_at=datetime.now(timezone.utc).isoformat(),
        inputs=_request_snapshot(request),
        routes=tuple(routes),
        unassigned=tuple(unassigned),
        assumptions=(
            "Travel times and geometry are derived from the configured road-routing provider.",
            "Plans are proposed assignments, not observed telemetry.",
            "Service times, capacities, shifts, territories, skills, priorities, and "
            "time windows are enforced when supplied.",
        ),
    )


__all__ = [
    "OsrmRoadProvider",
    "PlanRequest",
    "PlanResource",
    "PlanStop",
    "RoadProvider",
    "RoadRoute",
    "RoutePlan",
    "RoutePlanningError",
    "plan_routes",
]
