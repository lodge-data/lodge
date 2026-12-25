"""Shared physical-world measurements for governed Franka drawer execution."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

try:
    from .joint_motion import JointPositionSafetyGate, tensor_values
except ImportError:
    from joint_motion import JointPositionSafetyGate, tensor_values

SUPPORTED_CABINET_OFFSET_M = (0.8, 0.0, 0.4)
SUPPORTED_DRAWER_OPEN_AXIS = (-1.0, 0.0, 0.0)
SUPPORTED_LAYOUT_TOLERANCE_M = 0.01
SUPPORTED_ORIENTATION_TOLERANCE = 1e-4
MEASURED_VELOCITY_TOLERANCE_FRACTION = 0.2


def build_safety_gate(
    *,
    spec: Any,
    joint_names: list[str] | tuple[str, ...],
    lower_limits: list[float],
    upper_limits: list[float],
    maximum_velocities: list[float],
) -> JointPositionSafetyGate:
    return JointPositionSafetyGate(
        joint_names=joint_names,
        lower_limits=lower_limits,
        upper_limits=upper_limits,
        maximum_velocities=maximum_velocities,
        measured_position_tolerances=[
            *([spec.arm_position_tolerance_radians] * 7),
            spec.gripper_position_tolerance_m,
        ],
        maximum_target_limit_overshoots=[
            *([spec.arm_target_limit_overshoot_radians] * 7),
            spec.gripper_target_limit_overshoot_m,
        ],
        measured_velocity_tolerance_fraction=MEASURED_VELOCITY_TOLERANCE_FRACTION,
    )


def entity_transforms(
    robot_position: list[float],
    robot_orientation: list[float],
    cabinet_position: list[float],
    cabinet_orientation: list[float],
    drawer_position: list[float],
    drawer_orientation: list[float],
    target_position: list[float],
    target_orientation: list[float],
) -> dict[str, dict[str, list[float]]]:
    return {
        "manipulator": {
            "position_m": robot_position,
            "orientation_wxyz": robot_orientation,
        },
        "cabinet": {
            "position_m": cabinet_position,
            "orientation_wxyz": cabinet_orientation,
        },
        "drawer": {
            "position_m": drawer_position,
            "orientation_wxyz": drawer_orientation,
        },
        "target": {
            "position_m": target_position,
            "orientation_wxyz": target_orientation,
        },
    }


def require_supported_layout(
    robot_position: list[float],
    robot_orientation_wxyz: list[float],
    cabinet_position: list[float],
    cabinet_orientation_wxyz: list[float],
) -> None:
    for label, orientation in (
        ("manipulator", robot_orientation_wxyz),
        ("cabinet", cabinet_orientation_wxyz),
    ):
        if any(
            abs(actual - expected) > SUPPORTED_ORIENTATION_TOLERANCE
            for actual, expected in zip(orientation, (1.0, 0.0, 0.0, 0.0), strict=True)
        ):
            raise ValueError(
                f"{label} orientation is outside the governed Franka drawer controller domain"
            )
    offset = [cabinet_position[index] - robot_position[index] for index in range(3)]
    if any(
        abs(actual - expected) > SUPPORTED_LAYOUT_TOLERANCE_M
        for actual, expected in zip(offset, SUPPORTED_CABINET_OFFSET_M, strict=True)
    ):
        raise ValueError("cabinet-to-manipulator transform is outside the controller domain")


def requested_opening(drawer_position: list[float], target_position: list[float]) -> float:
    displacement = [target_position[index] - drawer_position[index] for index in range(3)]
    opening = sum(displacement[index] * SUPPORTED_DRAWER_OPEN_AXIS[index] for index in range(3))
    expected = [opening * component for component in SUPPORTED_DRAWER_OPEN_AXIS]
    if any(
        abs(actual - required) > 0.01
        for actual, required in zip(displacement, expected, strict=True)
    ):
        raise ValueError("drawer target is outside the governed asset's opening axis")
    if not 0.1 <= opening <= 0.4:
        raise ValueError("drawer target opening must be between 0.1 m and 0.4 m")
    return opening


def omni_bytes(client: Any, path: str) -> bytes:
    result, _version, content = client.read_file(path)
    if result != client.Result.OK:
        raise ValueError(f"could not read Isaac artifact: {path} ({result})")
    return bytes(memoryview(content))


def drawer_opening(controller: Any) -> float:
    values = tensor_values(
        controller.cabinet.get_dof_positions(indices=[0], dof_indices=controller.drawer_link_idx)
    )
    if len(values) != 1:
        raise RuntimeError("Franka drawer controller returned an invalid drawer joint state")
    return values[0]


def drawer_sample(
    *,
    offset_seconds: float,
    initial_position_m: list[float],
    orientation_xyzw: list[float],
    opening_m: float,
) -> dict[str, Any]:
    return {
        "offset_seconds": offset_seconds,
        "position_m": [
            initial_position_m[index] + opening_m * SUPPORTED_DRAWER_OPEN_AXIS[index]
            for index in range(3)
        ],
        "orientation_quaternion_xyzw": orientation_xyzw,
    }


def drawer_observation(
    sample: dict[str, Any],
    *,
    entity_id: str,
    frame_entity_id: str,
) -> dict[str, Any]:
    return {
        "entity_id": entity_id,
        "frame_entity_id": frame_entity_id,
        "position_m": list(sample["position_m"]),
        "orientation_quaternion_xyzw": list(sample["orientation_quaternion_xyzw"]),
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "confidence": 1.0,
    }


__all__ = [
    "MEASURED_VELOCITY_TOLERANCE_FRACTION",
    "SUPPORTED_DRAWER_OPEN_AXIS",
    "build_safety_gate",
    "drawer_observation",
    "drawer_opening",
    "drawer_sample",
    "entity_transforms",
    "omni_bytes",
    "requested_opening",
    "require_supported_layout",
]
