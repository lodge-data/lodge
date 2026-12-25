"""Deterministic next-best-view planning from a frozen Lodge belief scene."""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from typing import Any

try:
    from .line_of_sight_sensor import LineOfSightSensorConfig
except ImportError:
    from line_of_sight_sensor import LineOfSightSensorConfig  # type: ignore[no-redef]

MAX_CANDIDATES = 64
MAX_TARGETS = 100


@dataclass(frozen=True)
class ActiveViewpointConfig:
    target_entity_ids: tuple[str, ...]
    candidate_count: int
    standoff_m: float
    height_offset_m: float
    clearance_m: float
    motion_frames: int


@dataclass(frozen=True)
class PlannedViewpoint:
    position_m: tuple[float, float, float]
    orientation_quaternion_xyzw: tuple[float, float, float, float]
    visible_target_entity_ids: tuple[str, ...]
    candidate_index: int
    candidate_count: int
    motion_frames: int
    planning_input_sha256: str

    def report(self) -> dict[str, Any]:
        return {
            "candidate_count": self.candidate_count,
            "candidate_index": self.candidate_index,
            "motion_frames": self.motion_frames,
            "motion_model": "kinematic_straight_line_belief_box_screened",
            "orientation_quaternion_xyzw": list(self.orientation_quaternion_xyzw),
            "planning_input_sha256": self.planning_input_sha256,
            "planning_source": "frozen_world_snapshot",
            "position_m": list(self.position_m),
            "visible_target_entity_ids": list(self.visible_target_entity_ids),
        }


def plan_active_viewpoint(
    scene: dict[str, Any],
    sensor: LineOfSightSensorConfig,
) -> PlannedViewpoint | None:
    config = _config(scene, sensor)
    if config is None:
        return None
    observer = _entity(scene, sensor.observer_entity_id)
    start_position, _ = _frame(observer, label="observer")
    targets = [_entity(scene, entity_id) for entity_id in config.target_entity_ids]
    target_positions = [_frame(target, label="target")[0] for target in targets]
    center = tuple(
        sum(point[axis] for point in target_positions) / len(targets) for axis in range(3)
    )
    motion_obstacles = [
        box
        for entity in scene.get("entities", [])
        if isinstance(entity, dict)
        and entity.get("id") != sensor.observer_entity_id
        and (box := _box(entity)) is not None
    ]
    visibility_obstacles = [
        box for box in motion_obstacles if box["entity_id"] not in config.target_entity_ids
    ]
    planning_input = {
        "config": {
            "candidate_count": config.candidate_count,
            "clearance_m": config.clearance_m,
            "height_offset_m": config.height_offset_m,
            "motion_frames": config.motion_frames,
            "standoff_m": config.standoff_m,
            "target_entity_ids": list(config.target_entity_ids),
        },
        "motion_obstacles": motion_obstacles,
        "observer_entity_id": sensor.observer_entity_id,
        "observer_position_m": list(start_position),
        "sensor": {
            "field_of_view_degrees": sensor.field_of_view_degrees,
            "local_forward": list(sensor.local_forward),
            "local_origin_m": list(sensor.local_origin_m),
            "max_range_m": sensor.max_range_m,
        },
        "targets": [
            {"entity_id": entity_id, "position_m": list(position)}
            for entity_id, position in zip(config.target_entity_ids, target_positions, strict=True)
        ],
    }
    digest = hashlib.sha256(_canonical_json(planning_input)).hexdigest()
    choices: list[
        tuple[
            int,
            float,
            int,
            tuple[float, float, float],
            tuple[float, float, float, float],
            tuple[str, ...],
        ]
    ] = []
    for index in range(config.candidate_count):
        angle = 2.0 * math.pi * index / config.candidate_count
        origin = _vector(
            (
                center[0] + config.standoff_m * math.cos(angle),
                center[1] + config.standoff_m * math.sin(angle),
                center[2] + config.height_offset_m,
            ),
            3,
            "candidate origin",
        )
        direction = _unit(_subtract(center, origin), label="candidate viewing direction")
        orientation = _rotation_between(sensor.local_forward, direction)
        frame_position = _subtract(origin, _rotate(sensor.local_origin_m, orientation))
        if any(
            _inside_box(frame_position, box, margin=config.clearance_m) for box in motion_obstacles
        ):
            continue
        if any(
            _segment_intersects_box(start_position, frame_position, box, margin=config.clearance_m)
            for box in motion_obstacles
        ):
            continue
        visible = tuple(
            entity_id
            for entity_id, position in zip(config.target_entity_ids, target_positions, strict=True)
            if _target_is_visible_in_belief(
                origin,
                direction,
                position,
                sensor=sensor,
                obstacles=visibility_obstacles,
                clearance_m=config.clearance_m,
            )
        )
        if visible:
            choices.append(
                (
                    -len(visible),
                    math.dist(start_position, frame_position),
                    index,
                    frame_position,
                    orientation,
                    visible,
                )
            )
    if not choices:
        raise ValueError("active viewpoint search found no collision-free view of a target")
    _, _, index, position, orientation, visible = min(choices)
    return PlannedViewpoint(
        position_m=position,
        orientation_quaternion_xyzw=orientation,
        visible_target_entity_ids=visible,
        candidate_index=index,
        candidate_count=config.candidate_count,
        motion_frames=config.motion_frames,
        planning_input_sha256=digest,
    )


def _config(
    scene: dict[str, Any], sensor: LineOfSightSensorConfig
) -> ActiveViewpointConfig | None:
    raw = sensor.active_viewpoint
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("active viewpoint configuration must be an object")
    allowed = {
        "target_entity_ids",
        "candidate_count",
        "standoff_m",
        "height_offset_m",
        "clearance_m",
        "motion_frames",
    }
    if not set(raw) <= allowed:
        raise ValueError("active viewpoint configuration has unsupported fields")
    ids = raw.get("target_entity_ids")
    if not isinstance(ids, list) or not 1 <= len(ids) <= MAX_TARGETS:
        raise ValueError("active viewpoint search requires a bounded target list")
    target_ids = tuple(str(value) for value in ids)
    if len(set(target_ids)) != len(target_ids):
        raise ValueError("active viewpoint target identities must be unique")
    scene_ids = {
        entity.get("id") for entity in scene.get("entities", []) if isinstance(entity, dict)
    }
    if any(
        entity_id not in scene_ids or entity_id == sensor.observer_entity_id
        for entity_id in target_ids
    ):
        raise ValueError("active viewpoint target is outside the frozen scene")
    count = raw.get("candidate_count", 16)
    frames = raw.get("motion_frames", 30)
    if not isinstance(count, int) or isinstance(count, bool) or not 4 <= count <= MAX_CANDIDATES:
        raise ValueError(f"active viewpoint candidate count must be between 4 and {MAX_CANDIDATES}")
    if not isinstance(frames, int) or isinstance(frames, bool) or not 1 <= frames <= 10_000:
        raise ValueError("active viewpoint motion frames must be between 1 and 10000")
    standoff = _bounded(
        raw.get("standoff_m", min(1.0, sensor.max_range_m)), "standoff", 0.05, sensor.max_range_m
    )
    height_offset = _signed_bounded(
        raw.get("height_offset_m", 0.2), "height offset", sensor.max_range_m
    )
    return ActiveViewpointConfig(
        target_entity_ids=target_ids,
        candidate_count=count,
        standoff_m=standoff,
        height_offset_m=height_offset,
        clearance_m=_bounded(
            raw.get("clearance_m", 0.1), "clearance", 0.0, 100.0, inclusive_minimum=True
        ),
        motion_frames=frames,
    )


def _entity(scene: dict[str, Any], entity_id: str) -> dict[str, Any]:
    rows = [
        row
        for row in scene.get("entities", [])
        if isinstance(row, dict) and row.get("id") == entity_id
    ]
    if len(rows) != 1:
        raise ValueError("active viewpoint entity is missing from the frozen scene")
    return rows[0]


def _frame(
    entity: dict[str, Any], *, label: str
) -> tuple[tuple[float, float, float], tuple[float, float, float, float]]:
    frame = entity.get("frame")
    if not isinstance(frame, dict):
        raise ValueError(f"active viewpoint {label} has no resolved frame")
    return _vector(frame.get("position_m"), 3, f"{label} position"), _unit_quaternion(
        frame.get("orientation_quaternion_xyzw"), f"{label} orientation"
    )


def _box(entity: dict[str, Any]) -> dict[str, Any] | None:
    geometry = entity.get("geometry")
    if not isinstance(geometry, dict) or geometry.get("kind") != "box":
        return None
    position, orientation = _frame(entity, label="obstacle")
    dimensions = _vector(geometry.get("dimensions_m"), 3, "obstacle dimensions")
    if any(value <= 0 for value in dimensions):
        raise ValueError("active viewpoint obstacle dimensions must be positive")
    return {
        "entity_id": str(entity.get("id")),
        "position_m": list(position),
        "orientation_quaternion_xyzw": list(orientation),
        "dimensions_m": list(dimensions),
    }


def _target_is_visible_in_belief(origin, forward, target, *, sensor, obstacles, clearance_m):
    offset = _subtract(target, origin)
    distance = math.dist(origin, target)
    if distance <= 1e-6 or distance > sensor.max_range_m:
        return False
    direction = _unit(offset, label="target direction")
    angle = math.degrees(math.acos(max(-1.0, min(1.0, _dot(forward, direction)))))
    return angle <= sensor.field_of_view_degrees / 2.0 and not any(
        _segment_intersects_box(origin, target, box, margin=clearance_m) for box in obstacles
    )


def _inside_box(point, box, *, margin):
    local = _rotate(
        _subtract(point, tuple(box["position_m"])),
        _conjugate(tuple(box["orientation_quaternion_xyzw"])),
    )
    return all(abs(local[axis]) <= box["dimensions_m"][axis] / 2.0 + margin for axis in range(3))


def _segment_intersects_box(start, end, box, *, margin):
    inverse = _conjugate(tuple(box["orientation_quaternion_xyzw"]))
    center = tuple(box["position_m"])
    local_start = _rotate(_subtract(start, center), inverse)
    local_end = _rotate(_subtract(end, center), inverse)
    delta = _subtract(local_end, local_start)
    lower, upper = 0.0, 1.0
    for axis in range(3):
        extent = box["dimensions_m"][axis] / 2.0 + margin
        if abs(delta[axis]) <= 1e-12:
            if abs(local_start[axis]) > extent:
                return False
            continue
        near = (-extent - local_start[axis]) / delta[axis]
        far = (extent - local_start[axis]) / delta[axis]
        near, far = min(near, far), max(near, far)
        lower, upper = max(lower, near), min(upper, far)
        if lower > upper:
            return False
    return upper >= 1e-6 and lower <= 1.0 - 1e-6


def _rotation_between(source, target):
    source = _unit(source, label="sensor forward")
    target = _unit(target, label="view direction")
    dot = max(-1.0, min(1.0, _dot(source, target)))
    if dot < -0.999999:
        axis = _unit(
            _cross(source, (0.0, 0.0, 1.0) if abs(source[2]) < 0.9 else (0.0, 1.0, 0.0)),
            label="opposite axis",
        )
        return axis[0], axis[1], axis[2], 0.0
    cross = _cross(source, target)
    return _unit_quaternion([cross[0], cross[1], cross[2], 1.0 + dot], "view orientation")


def _rotate(vector, quaternion):
    x, y, z, w = _unit_quaternion(quaternion, "rotation")
    q = (x, y, z)
    first = _cross(q, vector)
    second = _cross(q, first)
    return tuple(vector[index] + 2.0 * (w * first[index] + second[index]) for index in range(3))


def _unit_quaternion(value, label):
    values = _vector(value, 4, label)
    length = math.sqrt(sum(component * component for component in values))
    if length <= 1e-9:
        raise ValueError(f"active viewpoint {label} cannot be zero")
    return tuple(component / length for component in values)


def _vector(value, length, label):
    if not isinstance(value, (list, tuple)) or len(value) != length:
        raise ValueError(f"active viewpoint {label} must contain {length} values")
    result = tuple(float(component) for component in value)
    if not all(math.isfinite(component) and abs(component) <= 1_000_000 for component in result):
        raise ValueError(f"active viewpoint {label} is outside local metric bounds")
    return result


def _bounded(value, label, minimum, maximum, *, inclusive_minimum=False):
    if isinstance(value, bool):
        raise ValueError(f"active viewpoint {label} must be numeric")
    number = float(value)
    valid_minimum = number >= minimum if inclusive_minimum else number > minimum
    if not math.isfinite(number) or not valid_minimum or number > maximum:
        raise ValueError(f"active viewpoint {label} is outside its bounded range")
    return number


def _signed_bounded(value, label, maximum):
    if isinstance(value, bool):
        raise ValueError(f"active viewpoint {label} must be numeric")
    number = float(value)
    if not math.isfinite(number) or abs(number) > maximum:
        raise ValueError(f"active viewpoint {label} is outside its bounded range")
    return number


def _unit(value, *, label):
    length = math.sqrt(sum(component * component for component in value))
    if not math.isfinite(length) or length <= 1e-9:
        raise ValueError(f"active viewpoint {label} cannot be zero")
    return tuple(component / length for component in value)


def _add(left, right):
    return tuple(left[index] + right[index] for index in range(3))


def _subtract(left, right):
    return tuple(left[index] - right[index] for index in range(3))


def _dot(left, right):
    return sum(left[index] * right[index] for index in range(3))


def _cross(left, right):
    return (
        left[1] * right[2] - left[2] * right[1],
        left[2] * right[0] - left[0] * right[2],
        left[0] * right[1] - left[1] * right[0],
    )


def _conjugate(quaternion):
    return -quaternion[0], -quaternion[1], -quaternion[2], quaternion[3]


def _canonical_json(payload):
    return json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")


__all__ = ["PlannedViewpoint", "plan_active_viewpoint"]
