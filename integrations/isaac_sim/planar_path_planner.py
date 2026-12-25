"""Deterministic planar paths derived only from frozen Lodge entity geometry."""

from __future__ import annotations

import hashlib
import heapq
import json
import math
from dataclasses import dataclass
from typing import Any, Iterable, Sequence

PLANNER_SCHEMA = "lodge.planar-visibility-path.v1"
MAX_PLANAR_OBSTACLES = 128
_EPSILON = 1e-9


class PlanarPathError(ValueError):
    """Raised when governed geometry cannot produce a bounded safe path."""


@dataclass(frozen=True)
class PlanarObstacle:
    entity_id: str
    canonical_name: str
    minimum_xy_m: tuple[float, float]
    maximum_xy_m: tuple[float, float]
    vertical_interval_m: tuple[float, float]
    geometry_kind: str

    def __post_init__(self) -> None:
        values = (*self.minimum_xy_m, *self.maximum_xy_m, *self.vertical_interval_m)
        if not self.entity_id or not self.canonical_name or not self.geometry_kind:
            raise PlanarPathError("planar obstacles require identity, name, and geometry kind")
        if not all(math.isfinite(value) for value in values):
            raise PlanarPathError("planar obstacle bounds must be finite")
        if any(
            lower >= upper
            for lower, upper in zip(
                (*self.minimum_xy_m, self.vertical_interval_m[0]),
                (*self.maximum_xy_m, self.vertical_interval_m[1]),
                strict=True,
            )
        ):
            raise PlanarPathError("planar obstacle bounds must have positive extent")

    def inflated(self, clearance_m: float) -> PlanarObstacle:
        return PlanarObstacle(
            entity_id=self.entity_id,
            canonical_name=self.canonical_name,
            minimum_xy_m=(
                self.minimum_xy_m[0] - clearance_m,
                self.minimum_xy_m[1] - clearance_m,
            ),
            maximum_xy_m=(
                self.maximum_xy_m[0] + clearance_m,
                self.maximum_xy_m[1] + clearance_m,
            ),
            vertical_interval_m=self.vertical_interval_m,
            geometry_kind=self.geometry_kind,
        )

    def as_payload(self) -> dict[str, Any]:
        return {
            "entity_id": self.entity_id,
            "canonical_name": self.canonical_name,
            "geometry_kind": self.geometry_kind,
            "minimum_xy_m": list(self.minimum_xy_m),
            "maximum_xy_m": list(self.maximum_xy_m),
            "vertical_interval_m": list(self.vertical_interval_m),
        }


@dataclass(frozen=True)
class PlanarPath:
    waypoints_xy_m: tuple[tuple[float, float], ...]
    obstacles: tuple[PlanarObstacle, ...]
    clearance_m: float
    body_vertical_interval_m: tuple[float, float]

    def __post_init__(self) -> None:
        if len(self.waypoints_xy_m) < 2:
            raise PlanarPathError("planar path requires start and goal waypoints")
        if not math.isfinite(self.clearance_m) or self.clearance_m <= 0:
            raise PlanarPathError("planar path clearance must be finite and positive")

    @property
    def length_m(self) -> float:
        return sum(
            math.dist(start, end)
            for start, end in zip(self.waypoints_xy_m, self.waypoints_xy_m[1:])
        )

    def as_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema": PLANNER_SCHEMA,
            "clearance_m": self.clearance_m,
            "body_vertical_interval_m": list(self.body_vertical_interval_m),
            "waypoints_xy_m": [list(point) for point in self.waypoints_xy_m],
            "path_length_m": self.length_m,
            "direct_path": len(self.waypoints_xy_m) == 2,
            "obstacles": [obstacle.as_payload() for obstacle in self.obstacles],
        }
        payload["sha256"] = _payload_sha256(payload)
        return payload


def plan_planar_path(
    *,
    start_xy_m: Sequence[float],
    goal_xy_m: Sequence[float],
    obstacles: Iterable[PlanarObstacle],
    clearance_m: float,
    body_vertical_interval_m: Sequence[float],
) -> PlanarPath:
    """Return the shortest visibility path around vertically relevant bounds."""

    start = _point(start_xy_m, label="path start")
    goal = _point(goal_xy_m, label="path goal")
    vertical = _interval(body_vertical_interval_m, label="body vertical interval")
    if not math.isfinite(clearance_m) or clearance_m <= 0:
        raise PlanarPathError("path clearance must be finite and positive")
    relevant = tuple(
        obstacle.inflated(clearance_m)
        for obstacle in obstacles
        if _intervals_overlap(vertical, obstacle.vertical_interval_m)
    )
    if len(relevant) > MAX_PLANAR_OBSTACLES:
        raise PlanarPathError(
            f"planar path has {len(relevant)} relevant obstacles; maximum is {MAX_PLANAR_OBSTACLES}"
        )
    for endpoint, label in ((start, "start"), (goal, "goal")):
        containing = next(
            (obstacle for obstacle in relevant if _strictly_inside(endpoint, obstacle)),
            None,
        )
        if containing is not None:
            raise PlanarPathError(
                f"path {label} lies inside the clearance bound for entity {containing.entity_id}"
            )
    if _segment_is_clear(start, goal, relevant):
        return PlanarPath((start, goal), relevant, clearance_m, vertical)

    nodes = [start, goal]
    for obstacle in relevant:
        minimum_x, minimum_y = obstacle.minimum_xy_m
        maximum_x, maximum_y = obstacle.maximum_xy_m
        nodes.extend(
            (
                (minimum_x, minimum_y),
                (minimum_x, maximum_y),
                (maximum_x, minimum_y),
                (maximum_x, maximum_y),
            )
        )
    usable = [
        point
        for index, point in enumerate(nodes)
        if index < 2 or not any(_strictly_inside(point, obstacle) for obstacle in relevant)
    ]
    adjacency: list[list[tuple[int, float]]] = [[] for _ in usable]
    for left in range(len(usable)):
        for right in range(left + 1, len(usable)):
            if not _segment_is_clear(usable[left], usable[right], relevant):
                continue
            distance = math.dist(usable[left], usable[right])
            if distance <= _EPSILON:
                continue
            adjacency[left].append((right, distance))
            adjacency[right].append((left, distance))
    route = _shortest_route(adjacency)
    if route is None:
        raise PlanarPathError("frozen entity geometry contains no clearance-safe planar path")
    waypoints = tuple(usable[index] for index in route)
    return PlanarPath(waypoints, relevant, clearance_m, vertical)


def obstacles_from_world_stage(
    scene: dict[str, Any],
    world_stage: dict[str, Any],
    *,
    excluded_entity_ids: set[str],
) -> tuple[PlanarObstacle, ...]:
    """Project verified local geometry bounds through each frozen belief frame."""

    entities = {
        entity.get("id"): entity
        for entity in scene.get("entities", [])
        if isinstance(entity, dict) and isinstance(entity.get("id"), str)
    }
    obstacles: list[PlanarObstacle] = []
    for staged in world_stage.get("instantiated_entities", []):
        if not isinstance(staged, dict):
            raise PlanarPathError("world stage contains malformed instantiated geometry")
        entity_id = staged.get("entity_id")
        if not isinstance(entity_id, str) or not entity_id:
            raise PlanarPathError("world stage geometry has no entity identity")
        if entity_id in excluded_entity_ids:
            continue
        try:
            entity = entities[entity_id]
        except KeyError as exc:
            raise PlanarPathError("world stage geometry escapes the frozen scene") from exc
        frame = entity.get("frame")
        if not isinstance(frame, dict):
            raise PlanarPathError("frozen scene entity has no spatial frame")
        geometry = entity.get("geometry")
        if isinstance(geometry, dict) and geometry.get("kind") == "box":
            dimensions = _vector(
                geometry.get("dimensions_m"), length=3, label="frozen box dimensions"
            )
            bounds: object = {
                "minimum_m": [-value / 2 for value in dimensions],
                "maximum_m": [value / 2 for value in dimensions],
            }
        else:
            bounds = staged.get("local_bounds_m")
        if not isinstance(bounds, dict):
            raise PlanarPathError("world stage geometry has no auditable local bounds")
        position = _vector(frame.get("position_m"), length=3, label="obstacle position")
        quaternion = _normalized_quaternion(
            frame.get("orientation_quaternion_xyzw"), label="obstacle orientation"
        )
        minimum = _vector(bounds.get("minimum_m"), length=3, label="geometry minimum")
        maximum = _vector(bounds.get("maximum_m"), length=3, label="geometry maximum")
        if any(lower >= upper for lower, upper in zip(minimum, maximum, strict=True)):
            raise PlanarPathError("world stage geometry bounds must have positive extent")
        corners = [
            _rotate_and_translate((x, y, z), quaternion=quaternion, translation=position)
            for x in (minimum[0], maximum[0])
            for y in (minimum[1], maximum[1])
            for z in (minimum[2], maximum[2])
        ]
        obstacles.append(
            PlanarObstacle(
                entity_id=entity_id,
                canonical_name=str(entity.get("canonical_name") or entity_id),
                minimum_xy_m=(
                    min(point[0] for point in corners),
                    min(point[1] for point in corners),
                ),
                maximum_xy_m=(
                    max(point[0] for point in corners),
                    max(point[1] for point in corners),
                ),
                vertical_interval_m=(
                    min(point[2] for point in corners),
                    max(point[2] for point in corners),
                ),
                geometry_kind=str(staged.get("geometry_kind") or "unknown"),
            )
        )
    return tuple(sorted(obstacles, key=lambda item: item.entity_id))


def body_bounds(
    entity: dict[str, Any],
    *,
    spawn_position_m: Sequence[float],
    additional_clearance_m: float,
) -> tuple[float, tuple[float, float]]:
    """Derive a conservative circular footprint and vertical band from entity geometry."""

    geometry = entity.get("geometry")
    properties = entity.get("properties")
    dimensions_value = (
        geometry.get("dimensions_m")
        if isinstance(geometry, dict) and geometry.get("kind") == "box"
        else properties.get("physical_dimensions_m")
        if isinstance(properties, dict)
        else None
    )
    dimensions = _vector(dimensions_value, length=3, label="mobile physical dimensions")
    if any(value <= 0 for value in dimensions):
        raise PlanarPathError("mobile resource dimensions must be positive")
    if not math.isfinite(additional_clearance_m) or not 0.01 <= additional_clearance_m <= 2:
        raise PlanarPathError("additional path clearance must be between 0.01 and 2 meters")
    spawn = _vector(spawn_position_m, length=3, label="mobile spawn position")
    radius = math.hypot(dimensions[0], dimensions[1]) / 2 + additional_clearance_m
    return radius, (spawn[2] - dimensions[2] / 2, spawn[2] + dimensions[2] / 2)


def _shortest_route(adjacency: list[list[tuple[int, float]]]) -> list[int] | None:
    distances = [math.inf] * len(adjacency)
    previous: list[int | None] = [None] * len(adjacency)
    distances[0] = 0.0
    pending = [(0.0, 0)]
    while pending:
        distance, node = heapq.heappop(pending)
        if distance > distances[node] + _EPSILON:
            continue
        if node == 1:
            break
        for neighbor, weight in adjacency[node]:
            candidate = distance + weight
            if candidate + _EPSILON >= distances[neighbor]:
                continue
            distances[neighbor] = candidate
            previous[neighbor] = node
            heapq.heappush(pending, (candidate, neighbor))
    if not math.isfinite(distances[1]):
        return None
    route = [1]
    while route[-1] != 0:
        parent = previous[route[-1]]
        if parent is None:
            raise PlanarPathError("planar path predecessor chain is incomplete")
        route.append(parent)
    route.reverse()
    return route


def _segment_is_clear(
    start: tuple[float, float],
    end: tuple[float, float],
    obstacles: Sequence[PlanarObstacle],
) -> bool:
    return not any(_segment_enters_obstacle(start, end, obstacle) for obstacle in obstacles)


def _segment_enters_obstacle(
    start: tuple[float, float],
    end: tuple[float, float],
    obstacle: PlanarObstacle,
) -> bool:
    minimum_x, minimum_y = obstacle.minimum_xy_m
    maximum_x, maximum_y = obstacle.maximum_xy_m
    if (
        max(start[0], end[0]) < minimum_x - _EPSILON
        or min(start[0], end[0]) > maximum_x + _EPSILON
        or max(start[1], end[1]) < minimum_y - _EPSILON
        or min(start[1], end[1]) > maximum_y + _EPSILON
    ):
        return False
    enter, leave = 0.0, 1.0
    delta = (end[0] - start[0], end[1] - start[1])
    for origin, direction, lower, upper in (
        (start[0], delta[0], minimum_x, maximum_x),
        (start[1], delta[1], minimum_y, maximum_y),
    ):
        if abs(direction) <= _EPSILON:
            if origin < lower - _EPSILON or origin > upper + _EPSILON:
                return False
            continue
        first = (lower - origin) / direction
        second = (upper - origin) / direction
        interval_start, interval_end = sorted((first, second))
        enter = max(enter, interval_start)
        leave = min(leave, interval_end)
        if enter > leave + _EPSILON:
            return False
    if leave - enter <= _EPSILON:
        return False
    midpoint = (enter + leave) / 2
    point = (start[0] + midpoint * delta[0], start[1] + midpoint * delta[1])
    return _strictly_inside(point, obstacle)


def _strictly_inside(point: tuple[float, float], obstacle: PlanarObstacle) -> bool:
    return (
        obstacle.minimum_xy_m[0] + _EPSILON < point[0] < obstacle.maximum_xy_m[0] - _EPSILON
        and obstacle.minimum_xy_m[1] + _EPSILON < point[1] < obstacle.maximum_xy_m[1] - _EPSILON
    )


def _rotate_and_translate(
    point: tuple[float, float, float],
    *,
    quaternion: tuple[float, float, float, float],
    translation: tuple[float, float, float],
) -> tuple[float, float, float]:
    x, y, z, w = quaternion
    px, py, pz = point
    tx = 2 * (y * pz - z * py)
    ty = 2 * (z * px - x * pz)
    tz = 2 * (x * py - y * px)
    return (
        px + w * tx + (y * tz - z * ty) + translation[0],
        py + w * ty + (z * tx - x * tz) + translation[1],
        pz + w * tz + (x * ty - y * tx) + translation[2],
    )


def _intervals_overlap(left: tuple[float, float], right: tuple[float, float]) -> bool:
    return left[0] < right[1] - _EPSILON and right[0] < left[1] - _EPSILON


def _point(value: Sequence[float], *, label: str) -> tuple[float, float]:
    return _vector(value, length=2, label=label)


def _interval(value: Sequence[float], *, label: str) -> tuple[float, float]:
    result = _vector(value, length=2, label=label)
    if result[0] >= result[1]:
        raise PlanarPathError(f"{label} must have positive extent")
    return result


def _vector(value: object, *, length: int, label: str) -> tuple[float, ...]:
    if not isinstance(value, (list, tuple)) or len(value) != length:
        raise PlanarPathError(f"{label} must contain {length} coordinates")
    if any(
        isinstance(component, bool) or not isinstance(component, (int, float))
        for component in value
    ):
        raise PlanarPathError(f"{label} must be numeric")
    result = tuple(float(component) for component in value)
    if not all(math.isfinite(component) for component in result):
        raise PlanarPathError(f"{label} must be finite")
    return result


def _normalized_quaternion(value: object, *, label: str) -> tuple[float, float, float, float]:
    result = _vector(value, length=4, label=label)
    norm = math.sqrt(sum(component * component for component in result))
    if norm < _EPSILON:
        raise PlanarPathError(f"{label} cannot be zero")
    return tuple(component / norm for component in result)


def _payload_sha256(payload: dict[str, Any]) -> str:
    return hashlib.sha256(
        json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    ).hexdigest()


__all__ = [
    "MAX_PLANAR_OBSTACLES",
    "PLANNER_SCHEMA",
    "PlanarObstacle",
    "PlanarPath",
    "PlanarPathError",
    "body_bounds",
    "obstacles_from_world_stage",
    "plan_planar_path",
]
