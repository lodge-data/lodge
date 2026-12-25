"""Occlusion-gated environment observations for an Isaac world scene."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Callable

try:
    from .coverage_sensor import CoverageRayGridConfig, parse_coverage_ray_grid
    from .sensor_identity import IdentityModelConfig, parse_identity_model
    from .sensor_measurement import MeasurementModelConfig, parse_measurement_model
except ImportError:
    from coverage_sensor import (  # type: ignore[no-redef]
        CoverageRayGridConfig,
        parse_coverage_ray_grid,
    )
    from sensor_identity import (  # type: ignore[no-redef]
        IdentityModelConfig,
        parse_identity_model,
    )
    from sensor_measurement import (  # type: ignore[no-redef]
        MeasurementModelConfig,
        parse_measurement_model,
    )

MAX_TARGET_CHECKS_PER_TASK = 100_000
MAX_SENSORS_PER_TASK = 8


@dataclass(frozen=True)
class LineOfSightSensorConfig:
    observer_entity_id: str
    local_origin_m: tuple[float, float, float]
    local_forward: tuple[float, float, float]
    field_of_view_degrees: float
    max_range_m: float
    sample_interval_frames: int
    confidence: float
    active_viewpoint: dict[str, Any] | None
    measurement_model: MeasurementModelConfig
    identity_model: IdentityModelConfig
    coverage_ray_grid: CoverageRayGridConfig | None


def sensor_config(request: dict[str, Any], scene: dict[str, Any]) -> LineOfSightSensorConfig | None:
    configs = sensor_configs(request, scene)
    if not configs:
        return None
    if len(configs) != 1:
        raise ValueError("single line-of-sight sensor access cannot represent a sensor fleet")
    return configs[0]


def sensor_configs(
    request: dict[str, Any], scene: dict[str, Any]
) -> tuple[LineOfSightSensorConfig, ...]:
    parameters = request.get("parameters")
    raw = parameters.get("line_of_sight_sensor") if isinstance(parameters, dict) else None
    if raw is None:
        return ()
    rows = [raw] if isinstance(raw, dict) else raw
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_SENSORS_PER_TASK:
        raise ValueError(
            f"line-of-sight sensor configuration must be an object or a list of at most "
            f"{MAX_SENSORS_PER_TASK} objects"
        )
    configs = tuple(_sensor_config(row, scene) for row in rows)
    observer_ids = [config.observer_entity_id for config in configs]
    if len(set(observer_ids)) != len(observer_ids):
        raise ValueError("line-of-sight sensor observer identities must be unique")
    return configs


def _sensor_config(raw: object, scene: dict[str, Any]) -> LineOfSightSensorConfig:
    if not isinstance(raw, dict):
        raise ValueError("each line-of-sight sensor configuration must be an object")
    role = raw.get("observer_role", "observer")
    if not isinstance(role, str):
        raise ValueError("line-of-sight sensor observer role must be a string")
    role_ids = scene.get("roles", {}).get(role)
    if not isinstance(role_ids, list) or not role_ids:
        raise ValueError("line-of-sight sensor requires at least one observer role entity")
    observer_index = raw.get("observer_index", 0)
    if (
        not isinstance(observer_index, int)
        or isinstance(observer_index, bool)
        or not 0 <= observer_index < len(role_ids)
    ):
        raise ValueError("line-of-sight sensor observer index is outside its role assignment")
    local_origin = _vector(raw.get("local_origin_m", [0.0, 0.0, 0.0]), "local origin")
    local_forward = _unit_vector(raw.get("local_forward", [1.0, 0.0, 0.0]), "local forward")
    field_of_view = _bounded_float(
        raw.get("field_of_view_degrees", 90.0),
        label="field of view",
        minimum=0.0,
        maximum=180.0,
    )
    max_range = _bounded_float(
        raw.get("max_range_m", 5.0), label="maximum range", minimum=0.0, maximum=1000.0
    )
    interval = raw.get("sample_interval_frames", 30)
    if not isinstance(interval, int) or isinstance(interval, bool) or not 1 <= interval <= 10_000:
        raise ValueError("line-of-sight sensor sample interval must be between 1 and 10000")
    confidence = float(raw.get("confidence", 0.9))
    if not math.isfinite(confidence) or not 0.0 <= confidence <= 1.0:
        raise ValueError("line-of-sight sensor confidence must be between zero and one")
    active_viewpoint = raw.get("active_viewpoint")
    if active_viewpoint is not None and not isinstance(active_viewpoint, dict):
        raise ValueError("active viewpoint configuration must be an object")
    coverage_ray_grid = parse_coverage_ray_grid(
        raw.get("coverage_ray_grid"),
        horizontal_field_of_view_degrees=field_of_view,
    )
    return LineOfSightSensorConfig(
        observer_entity_id=role_ids[observer_index],
        local_origin_m=local_origin,
        local_forward=local_forward,
        field_of_view_degrees=field_of_view,
        max_range_m=max_range,
        sample_interval_frames=interval,
        confidence=confidence,
        active_viewpoint=dict(active_viewpoint) if active_viewpoint is not None else None,
        measurement_model=parse_measurement_model(
            raw.get("measurement_model"),
            max_range_m=max_range,
        ),
        identity_model=parse_identity_model(
            raw.get("identity_model"),
            scene_entity_ids={str(entity.get("id")) for entity in scene.get("entities", [])},
        ),
        coverage_ray_grid=coverage_ray_grid,
    )


def visible_entity_prim_paths(
    stage: Any,
    *,
    scene: dict[str, Any],
    world_stage: dict[str, Any],
    config: LineOfSightSensorConfig,
    observer_frame: dict[str, Any] | None = None,
    raycast_closest: Callable[
        [tuple[float, float, float], tuple[float, float, float], float], object
    ],
    diagnostics: dict[str, Any] | None = None,
) -> list[tuple[str, str]]:
    origin, orientation = sensor_world_pose(
        scene=scene,
        config=config,
        observer_frame=observer_frame,
    )
    forward = _unit(_rotate(config.local_forward, orientation), label="world forward")
    visible: list[tuple[str, str]] = []
    for candidate in world_stage.get("instantiated_entities", []):
        if not isinstance(candidate, dict):
            raise ValueError("Isaac world stage contains a malformed entity record")
        entity_id = candidate.get("entity_id")
        prim_path = candidate.get("prim_path")
        if not isinstance(entity_id, str) or not isinstance(prim_path, str):
            raise ValueError("Isaac world stage entity record has no identity or prim path")
        target = _world_position(stage, prim_path)
        offset = tuple(target[index] - origin[index] for index in range(3))
        distance = math.sqrt(sum(component * component for component in offset))
        if distance <= 1e-6 or distance > config.max_range_m:
            _record_probe(
                diagnostics,
                entity_id,
                "outside_range",
                distance=distance,
                origin=origin,
                target=target,
            )
            continue
        direction = tuple(component / distance for component in offset)
        angle = math.degrees(math.acos(max(-1.0, min(1.0, _dot(forward, direction)))))
        if angle > config.field_of_view_degrees / 2.0:
            _record_probe(
                diagnostics,
                entity_id,
                "outside_fov",
                distance=distance,
                angle=angle,
                origin=origin,
                target=target,
            )
            continue
        hit = raycast_closest(origin, direction, distance + 1e-4)
        hit_path = _hit_path(hit)
        if hit_path == prim_path or hit_path.startswith(f"{prim_path}/"):
            visible.append((entity_id, prim_path))
            _record_probe(
                diagnostics,
                entity_id,
                "visible",
                distance=distance,
                angle=angle,
                hit_path=hit_path,
                origin=origin,
                target=target,
            )
        else:
            _record_probe(
                diagnostics,
                entity_id,
                "occluded",
                distance=distance,
                angle=angle,
                hit_path=hit_path,
                origin=origin,
                target=target,
            )
    return visible


def sensor_world_pose(
    *,
    scene: dict[str, Any],
    config: LineOfSightSensorConfig,
    observer_frame: dict[str, Any] | None,
) -> tuple[tuple[float, float, float], tuple[float, float, float, float]]:
    observer = _entity(scene, config.observer_entity_id)
    frame = observer_frame if observer_frame is not None else observer.get("frame")
    if not isinstance(frame, dict):
        raise ValueError("line-of-sight observer has no resolved frame")
    observer_position = _vector(frame.get("position_m"), "observer position")
    orientation = _quaternion(frame.get("orientation_quaternion_xyzw"), "observer orientation")
    return _add(observer_position, _rotate(config.local_origin_m, orientation)), orientation


def _record_probe(
    diagnostics: dict[str, Any] | None,
    entity_id: str,
    outcome: str,
    *,
    distance: float,
    origin: tuple[float, float, float],
    target: tuple[float, float, float],
    angle: float | None = None,
    hit_path: str | None = None,
) -> None:
    if diagnostics is None:
        return
    counts = diagnostics.setdefault("outcome_counts", {})
    counts[outcome] = counts.get(outcome, 0) + 1
    diagnostics.setdefault("last_probe_by_entity", {})[entity_id] = {
        "outcome": outcome,
        "distance_m": distance,
        "origin_m": list(origin),
        "target_m": list(target),
        **({"angle_degrees": angle} if angle is not None else {}),
        **({"hit_prim_path": hit_path} if hit_path else {}),
    }


def physx_raycast_closest() -> Callable[
    [tuple[float, float, float], tuple[float, float, float], float], object
]:
    import omni.physx

    query = omni.physx.get_physx_scene_query_interface()

    def cast(
        origin: tuple[float, float, float],
        direction: tuple[float, float, float],
        distance: float,
    ) -> object:
        return query.raycast_closest(origin, direction, distance)

    return cast


def _world_position(stage: Any, prim_path: str) -> tuple[float, float, float]:
    from pxr import UsdGeom

    prim = stage.GetPrimAtPath(prim_path)
    if not prim.IsValid():
        raise RuntimeError(f"Isaac sensor target prim is unavailable: {prim_path}")
    translation = UsdGeom.XformCache().GetLocalToWorldTransform(prim).ExtractTranslation()
    return tuple(float(translation[index]) for index in range(3))


def _hit_path(hit: object) -> str:
    if not isinstance(hit, dict) or hit.get("hit") is not True:
        return ""
    for key in ("collision", "rigidBody"):
        value = hit.get(key)
        if value is not None and str(value):
            return str(value)
    return ""


def _entity(scene: dict[str, Any], entity_id: str) -> dict[str, Any]:
    matches = [entity for entity in scene.get("entities", []) if entity.get("id") == entity_id]
    if len(matches) != 1:
        raise ValueError("line-of-sight observer is missing from the frozen scene")
    return matches[0]


def _vector(value: object, label: str) -> tuple[float, float, float]:
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"line-of-sight sensor {label} must contain three values")
    result = tuple(float(component) for component in value)
    if not all(math.isfinite(component) for component in result):
        raise ValueError(f"line-of-sight sensor {label} must be finite")
    return result


def _unit_vector(value: object, label: str) -> tuple[float, float, float]:
    return _unit(_vector(value, label), label=label)


def _quaternion(value: object, label: str) -> tuple[float, float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 4:
        raise ValueError(f"line-of-sight sensor {label} must contain four values")
    result = tuple(float(component) for component in value)
    if not all(math.isfinite(component) for component in result):
        raise ValueError(f"line-of-sight sensor {label} must be finite")
    return result


def _unit(value: tuple[float, float, float], *, label: str) -> tuple[float, float, float]:
    length = math.sqrt(sum(component * component for component in value))
    if not math.isfinite(length) or length <= 1e-9:
        raise ValueError(f"line-of-sight sensor {label} cannot be zero")
    return tuple(component / length for component in value)


def _bounded_float(value: object, *, label: str, minimum: float, maximum: float) -> float:
    number = float(value)
    if not math.isfinite(number) or not minimum < number <= maximum:
        raise ValueError(
            f"line-of-sight sensor {label} must be greater than {minimum:g} and at most {maximum:g}"
        )
    return number


def _rotate(
    vector: tuple[float, float, float], quaternion_xyzw: tuple[float, float, float, float]
) -> tuple[float, float, float]:
    x, y, z, w = quaternion_xyzw
    norm = math.sqrt(x * x + y * y + z * z + w * w)
    if not math.isfinite(norm) or norm <= 1e-9:
        raise ValueError("line-of-sight observer orientation is invalid")
    x, y, z, w = x / norm, y / norm, z / norm, w / norm
    q = (x, y, z)
    cross_one = _cross(q, vector)
    cross_two = _cross(q, cross_one)
    return tuple(
        vector[index] + 2.0 * (w * cross_one[index] + cross_two[index]) for index in range(3)
    )


def _cross(
    left: tuple[float, float, float], right: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (
        left[1] * right[2] - left[2] * right[1],
        left[2] * right[0] - left[0] * right[2],
        left[0] * right[1] - left[1] * right[0],
    )


def _dot(left: tuple[float, float, float], right: tuple[float, float, float]) -> float:
    return sum(left[index] * right[index] for index in range(3))


def _add(
    left: tuple[float, float, float], right: tuple[float, float, float]
) -> tuple[float, float, float]:
    return tuple(left[index] + right[index] for index in range(3))


__all__ = [
    "LineOfSightSensorConfig",
    "MAX_SENSORS_PER_TASK",
    "MAX_TARGET_CHECKS_PER_TASK",
    "physx_raycast_closest",
    "sensor_config",
    "sensor_configs",
    "sensor_world_pose",
    "visible_entity_prim_paths",
]
