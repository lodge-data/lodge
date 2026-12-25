"""Validate ontology-authored parameters for governed Franka drawer execution."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Literal

LEARNED_TASK_TYPE = "isaac.franka.learned_open_drawer.v1"
RECORDED_TASK_TYPE = "isaac.franka.recorded_open_drawer.v1"
SUPPORTED_TASK_TYPES = frozenset({LEARNED_TASK_TYPE, RECORDED_TASK_TYPE})
MAX_SPATIAL_OUTCOME_SAMPLES = 240


@dataclass(frozen=True)
class FrankaDrawerSpec:
    motion_source: Literal["learned", "recorded"]
    manipulator_role: str
    cabinet_role: str
    drawer_role: str
    target_role: str
    maximum_physics_steps: int
    observation_interval_steps: int
    goal_tolerance_m: float
    arm_position_tolerance_radians: float
    gripper_position_tolerance_m: float
    arm_target_limit_overshoot_radians: float
    gripper_target_limit_overshoot_m: float


def parse_franka_drawer_spec(request: dict[str, Any]) -> FrankaDrawerSpec:
    task_type = request.get("task_type")
    if task_type not in SUPPORTED_TASK_TYPES:
        raise ValueError(f"Franka drawer runner requires one of {sorted(SUPPORTED_TASK_TYPES)!r}")
    parameters = request.get("parameters")
    if not isinstance(parameters, dict):
        raise ValueError("Franka drawer parameters must be an object")
    allowed = {
        "manipulator_role",
        "cabinet_role",
        "drawer_role",
        "target_role",
        "maximum_physics_steps",
        "observation_interval_steps",
        "goal_tolerance_m",
        "arm_position_tolerance_radians",
        "gripper_position_tolerance_m",
        "arm_target_limit_overshoot_radians",
        "gripper_target_limit_overshoot_m",
    }
    unknown = set(parameters) - allowed
    if unknown:
        raise ValueError(f"Franka drawer parameters contain unsupported fields: {sorted(unknown)}")
    roles = (
        _role(parameters.get("manipulator_role"), label="manipulator"),
        _role(parameters.get("cabinet_role"), label="cabinet"),
        _role(parameters.get("drawer_role"), label="drawer"),
        _role(parameters.get("target_role"), label="target"),
    )
    if len(set(roles)) != len(roles):
        raise ValueError("Franka drawer roles must be distinct")
    maximum_steps = _bounded_integer(
        parameters.get("maximum_physics_steps", 300),
        minimum=60,
        maximum=5_000,
        label="maximum_physics_steps",
    )
    observation_interval = _bounded_integer(
        parameters.get("observation_interval_steps", 10),
        minimum=1,
        maximum=maximum_steps,
        label="observation_interval_steps",
    )
    if maximum_steps // observation_interval + 2 > MAX_SPATIAL_OUTCOME_SAMPLES:
        raise ValueError("Franka drawer sample schedule exceeds the spatial outcome limit")
    return FrankaDrawerSpec(
        motion_source="learned" if task_type == LEARNED_TASK_TYPE else "recorded",
        manipulator_role=roles[0],
        cabinet_role=roles[1],
        drawer_role=roles[2],
        target_role=roles[3],
        maximum_physics_steps=maximum_steps,
        observation_interval_steps=observation_interval,
        goal_tolerance_m=_bounded_number(
            parameters.get("goal_tolerance_m", 0.05),
            minimum=0.005,
            maximum=0.2,
            label="goal_tolerance_m",
        ),
        arm_position_tolerance_radians=_bounded_number(
            parameters.get("arm_position_tolerance_radians", 0.02),
            minimum=0.0,
            maximum=0.5,
            label="arm_position_tolerance_radians",
        ),
        gripper_position_tolerance_m=_bounded_number(
            parameters.get("gripper_position_tolerance_m", 0.002),
            minimum=0.0,
            maximum=0.02,
            label="gripper_position_tolerance_m",
        ),
        arm_target_limit_overshoot_radians=_bounded_number(
            parameters.get("arm_target_limit_overshoot_radians", 2.0),
            minimum=0.0,
            maximum=2.0,
            label="arm_target_limit_overshoot_radians",
        ),
        gripper_target_limit_overshoot_m=_bounded_number(
            parameters.get("gripper_target_limit_overshoot_m", 2.0),
            minimum=0.0,
            maximum=2.0,
            label="gripper_target_limit_overshoot_m",
        ),
    )


def opening_satisfies_goal(*, opening_m: float, requested_m: float, tolerance_m: float) -> bool:
    return opening_m + tolerance_m >= requested_m


def _role(value: object, *, label: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 64:
        raise ValueError(f"Franka drawer requires a {label} role name")
    return value


def _bounded_integer(value: object, *, minimum: int, maximum: int, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be an integer between {minimum} and {maximum}")
    return value


def _bounded_number(value: object, *, minimum: float, maximum: float, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be numeric")
    number = float(value)
    if not math.isfinite(number) or not minimum <= number <= maximum:
        raise ValueError(f"{label} must be between {minimum:g} and {maximum:g}")
    return number


__all__ = [
    "FrankaDrawerSpec",
    "LEARNED_TASK_TYPE",
    "MAX_SPATIAL_OUTCOME_SAMPLES",
    "RECORDED_TASK_TYPE",
    "SUPPORTED_TASK_TYPES",
    "opening_satisfies_goal",
    "parse_franka_drawer_spec",
]
