"""Kinematic execution of a planned sensor viewpoint in an Isaac stage."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from typing import Any

try:
    from .active_viewpoint import PlannedViewpoint
    from .line_of_sight_sensor import LineOfSightSensorConfig
except ImportError:
    from active_viewpoint import PlannedViewpoint  # type: ignore[no-redef]
    from line_of_sight_sensor import LineOfSightSensorConfig  # type: ignore[no-redef]

@dataclass
class ObserverMotion:
    entity_id: str
    prim_path: str
    start_position_m: tuple[float, float, float]
    start_orientation_xyzw: tuple[float, float, float, float]
    plan: PlannedViewpoint
    translate_op: Any
    orient_op: Any

    def pose_at(self, frame: int) -> dict[str, list[float]]:
        fraction = min(1.0, max(0.0, frame / self.plan.motion_frames))
        position = tuple(
            start + fraction * (end - start)
            for start, end in zip(
                self.start_position_m,
                self.plan.position_m,
                strict=True,
            )
        )
        orientation = _nlerp(
            self.start_orientation_xyzw,
            self.plan.orientation_quaternion_xyzw,
            fraction,
        )
        return {
            "position_m": list(position),
            "orientation_quaternion_xyzw": list(orientation),
        }

    def apply(self, frame: int) -> dict[str, list[float]]:
        from pxr import Gf

        pose = self.pose_at(frame)
        self.translate_op.Set(Gf.Vec3d(*pose["position_m"]))
        x, y, z, w = pose["orientation_quaternion_xyzw"]
        self.orient_op.Set(Gf.Quatf(w, Gf.Vec3f(x, y, z)))
        return pose


def stage_observer_motion(
    stage: Any,
    scene: dict[str, Any],
    sensor: LineOfSightSensorConfig,
    plan: PlannedViewpoint,
) -> ObserverMotion:
    from pxr import Gf, UsdGeom

    observer = _entity(scene, sensor.observer_entity_id)
    frame = observer.get("frame")
    if not isinstance(frame, dict):
        raise ValueError("active observer has no resolved frame")
    start_position = _vector(frame.get("position_m"), 3, "observer position")
    start_orientation = _unit_quaternion(
        frame.get("orientation_quaternion_xyzw"), "observer orientation"
    )
    UsdGeom.Xform.Define(stage, "/World/LodgeObservers")
    token = hashlib.sha256(sensor.observer_entity_id.encode("utf-8")).hexdigest()[:16]
    prim_path = f"/World/LodgeObservers/Observer_{token}"
    xform = UsdGeom.Xform.Define(stage, prim_path)
    prim = xform.GetPrim()
    prim.SetCustomDataByKey("lodge_entity_id", sensor.observer_entity_id)
    translate_op = xform.AddTranslateOp()
    orient_op = xform.AddOrientOp()
    translate_op.Set(Gf.Vec3d(*start_position))
    x, y, z, w = start_orientation
    orient_op.Set(Gf.Quatf(w, Gf.Vec3f(x, y, z)))
    return ObserverMotion(
        entity_id=sensor.observer_entity_id,
        prim_path=prim_path,
        start_position_m=start_position,
        start_orientation_xyzw=start_orientation,
        plan=plan,
        translate_op=translate_op,
        orient_op=orient_op,
    )


def _entity(scene: dict[str, Any], entity_id: str) -> dict[str, Any]:
    rows = [
        row
        for row in scene.get("entities", [])
        if isinstance(row, dict) and row.get("id") == entity_id
    ]
    if len(rows) != 1:
        raise ValueError("active observer is missing from the frozen scene")
    return rows[0]


def _vector(value: object, length: int, label: str) -> tuple:
    if not isinstance(value, (list, tuple)) or len(value) != length:
        raise ValueError(f"active {label} must contain {length} values")
    result = tuple(float(component) for component in value)
    if not all(math.isfinite(component) for component in result):
        raise ValueError(f"active {label} must be finite")
    return result


def _unit_quaternion(value: object, label: str) -> tuple[float, float, float, float]:
    components = _vector(value, 4, label)
    norm = math.sqrt(sum(component * component for component in components))
    if norm <= 1e-9:
        raise ValueError(f"active {label} cannot be zero")
    return tuple(component / norm for component in components)


def _nlerp(start, end, fraction):
    if sum(left * right for left, right in zip(start, end, strict=True)) < 0:
        end = tuple(-component for component in end)
    return _unit_quaternion(
        [left + fraction * (right - left) for left, right in zip(start, end, strict=True)],
        "interpolated observer orientation",
    )


__all__ = ["ObserverMotion", "stage_observer_motion"]
