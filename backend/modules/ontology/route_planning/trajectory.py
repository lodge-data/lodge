"""Turn an approved road route into a replayable scheduled trajectory.

This is a projection of an approved plan, not telemetry.  It only accepts
geometry returned by the road planner and preserves the planner's arrival and
departure times, including service pauses at stops.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from math import asin, cos, isfinite, radians, sin, sqrt
from typing import Any


class PlannedTrajectoryError(ValueError):
    """The persisted route cannot support an honest scheduled trajectory."""


@dataclass(frozen=True)
class PlannedTrajectoryPoint:
    timestamp: datetime
    lon: float
    lat: float


@dataclass(frozen=True)
class PlannedTrajectory:
    plan_id: str
    provider: str
    points: list[PlannedTrajectoryPoint]


def planned_trajectory(
    route: dict[str, Any] | None,
    *,
    window_start: datetime,
    window_end: datetime,
) -> PlannedTrajectory | None:
    """Project a persisted road plan into timestamped road vertices.

    ``None`` means the entity has no approved plan in the requested window.
    Malformed or non-road-backed plans fail closed instead of drawing a direct
    line between stops.
    """

    if not route or route.get("road_backed") is not True:
        return None
    if window_start > window_end:
        raise PlannedTrajectoryError("trajectory window start must not exceed end")
    provider = str(route.get("provider") or "").strip()
    plan_id = str(route.get("operation_run_id") or route.get("plan_id") or "").strip()
    if not provider or not plan_id:
        raise PlannedTrajectoryError("approved route is missing provider provenance")
    start = _instant(route.get("scheduled_start_at"), "scheduled_start_at")
    end = _instant(route.get("scheduled_end_at"), "scheduled_end_at")
    if end <= start:
        raise PlannedTrajectoryError("approved route has an invalid schedule")
    if end < window_start or start > window_end:
        return None

    geometry = route.get("geometry")
    if not isinstance(geometry, dict) or geometry.get("type") != "LineString":
        raise PlannedTrajectoryError("approved route has no road LineString")
    coordinates = _coordinates(geometry.get("coordinates"))
    stops = _stops(route.get("stops"), start=start, end=end)
    waypoint_indexes = _waypoint_indexes(coordinates, stops)

    anchors: list[tuple[int, datetime]] = [(0, start)]
    for stop, coordinate_index in zip(stops, waypoint_indexes, strict=True):
        anchors.append((coordinate_index, stop[0]))
        anchors.append((coordinate_index, stop[1]))
    anchors.append((len(coordinates) - 1, end))
    points = _timestamp_geometry(coordinates, anchors)
    clipped = _clip(points, start=window_start, end=window_end)
    if len(clipped) < 2:
        return None
    return PlannedTrajectory(
        plan_id=plan_id,
        provider=provider,
        points=clipped,
    )


def _instant(value: Any, field: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except (TypeError, ValueError) as exc:
        raise PlannedTrajectoryError(f"approved route has invalid {field}") from exc
    if parsed.tzinfo is None:
        raise PlannedTrajectoryError(f"approved route {field} must include a timezone")
    return parsed.astimezone(timezone.utc)


def _coordinates(value: Any) -> list[tuple[float, float]]:
    if not isinstance(value, list) or len(value) < 2:
        raise PlannedTrajectoryError("approved route has insufficient road geometry")
    result: list[tuple[float, float]] = []
    for raw in value:
        if not isinstance(raw, (list, tuple)) or len(raw) < 2:
            raise PlannedTrajectoryError("approved route contains an invalid road vertex")
        try:
            lon, lat = float(raw[0]), float(raw[1])
        except (TypeError, ValueError) as exc:
            raise PlannedTrajectoryError("approved route contains an invalid road vertex") from exc
        if not isfinite(lon) or not isfinite(lat) or not -180 <= lon <= 180 or not -90 <= lat <= 90:
            raise PlannedTrajectoryError("approved route contains an out-of-range road vertex")
        result.append((lon, lat))
    return result


def _stops(
    value: Any, *, start: datetime, end: datetime
) -> list[tuple[datetime, datetime, float, float]]:
    if value is None:
        return []
    if not isinstance(value, list):
        raise PlannedTrajectoryError("approved route stops must be a list")
    result: list[tuple[datetime, datetime, float, float]] = []
    cursor = start
    for raw in value:
        if not isinstance(raw, dict):
            raise PlannedTrajectoryError("approved route contains an invalid stop")
        arrival = _instant(raw.get("arrival_at"), "stop arrival_at")
        departure = _instant(raw.get("departure_at"), "stop departure_at")
        location = raw.get("location")
        if not isinstance(location, (list, tuple)) or len(location) < 2:
            raise PlannedTrajectoryError("approved route stop has no location")
        try:
            lon, lat = float(location[0]), float(location[1])
        except (TypeError, ValueError) as exc:
            raise PlannedTrajectoryError("approved route stop has an invalid location") from exc
        if arrival < cursor or departure < arrival or departure > end:
            raise PlannedTrajectoryError("approved route stop times are not sequential")
        result.append((arrival, departure, lon, lat))
        cursor = departure
    return result


def _waypoint_indexes(
    coordinates: list[tuple[float, float]],
    stops: list[tuple[datetime, datetime, float, float]],
) -> list[int]:
    indexes: list[int] = []
    lower = 0
    for _arrival, _departure, stop_lon, stop_lat in stops:
        upper = len(coordinates) - 1
        index = min(
            range(lower, upper + 1),
            key=lambda candidate: _distance_meters(
                coordinates[candidate], (stop_lon, stop_lat)
            ),
        )
        indexes.append(index)
        lower = index
    return indexes


def _timestamp_geometry(
    coordinates: list[tuple[float, float]],
    anchors: list[tuple[int, datetime]],
) -> list[PlannedTrajectoryPoint]:
    result: list[PlannedTrajectoryPoint] = []
    for anchor_index in range(len(anchors) - 1):
        start_index, start_time = anchors[anchor_index]
        end_index, end_time = anchors[anchor_index + 1]
        if end_index < start_index or end_time < start_time:
            raise PlannedTrajectoryError("approved route anchors are not sequential")
        if end_index == start_index:
            _append_point(result, start_time, coordinates[start_index])
            _append_point(result, end_time, coordinates[end_index])
            continue
        leg = coordinates[start_index : end_index + 1]
        distances = [0.0]
        for left, right in zip(leg, leg[1:], strict=False):
            distances.append(distances[-1] + _distance_meters(left, right))
        total = distances[-1]
        duration = (end_time - start_time).total_seconds()
        for coordinate, distance in zip(leg, distances, strict=True):
            ratio = distance / total if total > 0 else 0.0
            _append_point(
                result,
                datetime.fromtimestamp(start_time.timestamp() + duration * ratio, tz=timezone.utc),
                coordinate,
            )
    return result


def _distance_meters(left: tuple[float, float], right: tuple[float, float]) -> float:
    """Great-circle distance, including routes that cross the antimeridian."""

    left_lon, left_lat = map(radians, left)
    right_lon, right_lat = map(radians, right)
    delta_lon = right_lon - left_lon
    delta_lat = right_lat - left_lat
    haversine = sin(delta_lat / 2) ** 2 + (
        cos(left_lat) * cos(right_lat) * sin(delta_lon / 2) ** 2
    )
    return 12_742_000 * asin(sqrt(min(1.0, haversine)))


def _append_point(
    points: list[PlannedTrajectoryPoint],
    timestamp: datetime,
    coordinate: tuple[float, float],
) -> None:
    point = PlannedTrajectoryPoint(timestamp=timestamp, lon=coordinate[0], lat=coordinate[1])
    if points and points[-1] == point:
        return
    points.append(point)


def _clip(
    points: list[PlannedTrajectoryPoint],
    *,
    start: datetime,
    end: datetime,
) -> list[PlannedTrajectoryPoint]:
    if not points or end < points[0].timestamp or start > points[-1].timestamp:
        return []
    clipped: list[PlannedTrajectoryPoint] = []
    for left, right in zip(points, points[1:], strict=False):
        if left.timestamp <= start <= right.timestamp:
            clipped.append(_interpolate(left, right, start))
            break
    clipped.extend(point for point in points if start <= point.timestamp <= end)
    for left, right in zip(points, points[1:], strict=False):
        if left.timestamp <= end <= right.timestamp:
            clipped.append(_interpolate(left, right, end))
            break
    deduped: list[PlannedTrajectoryPoint] = []
    for point in sorted(clipped, key=lambda row: row.timestamp):
        if not deduped or point != deduped[-1]:
            deduped.append(point)
    return deduped


def _interpolate(
    left: PlannedTrajectoryPoint,
    right: PlannedTrajectoryPoint,
    at: datetime,
) -> PlannedTrajectoryPoint:
    span = (right.timestamp - left.timestamp).total_seconds()
    ratio = (at - left.timestamp).total_seconds() / span if span > 0 else 0.0
    return PlannedTrajectoryPoint(
        timestamp=at,
        lon=left.lon + (right.lon - left.lon) * ratio,
        lat=left.lat + (right.lat - left.lat) * ratio,
    )


__all__ = [
    "PlannedTrajectory",
    "PlannedTrajectoryError",
    "PlannedTrajectoryPoint",
    "planned_trajectory",
]
