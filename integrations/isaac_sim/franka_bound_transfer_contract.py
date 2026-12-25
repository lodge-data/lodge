"""Validate a Franka transfer against ontology-bound physics-stage entities."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

TASK_TYPE = "isaac.franka.bound_transfer.v1"


@dataclass(frozen=True)
class FrankaBoundTransferCommand:
    manipulator_entity_id: str
    payload_entity_id: str
    destination_entity_id: str
    settle_frames: int
    max_steps: int
    belief_tolerance_m: float
    delivery_tolerance_m: float
    grasp_retention_tolerance_m: float
    maximum_reach_m: float
    minimum_environment_clearance_m: float
    collision_model_uncertainty_m: float
    retreat_staging_offset_m: tuple[float, float, float]
    orientation_staging_offset_m: tuple[float, float, float]
    approach_direction: tuple[float, float, float]
    approach_distance_m: float
    source_clearance_offset_m: tuple[float, float, float]
    delivery_clearance_offset_m: tuple[float, float, float]
    grasp_entry_offset_m: tuple[float, float, float]
    post_grasp_offset_m: tuple[float, float, float]
    grasp_offset_m: tuple[float, float, float]
    grasp_orientation_candidates_wxyz: tuple[tuple[float, float, float, float], ...]
    position_tolerance_m: float
    orientation_tolerance_radians: float
    maximum_joint_tracking_error_radians: float
    maximum_joint_velocity_radians_per_second: float
    maximum_joint_acceleration_radians_per_second_squared: float
    insertion_waypoint_count: int
    delivery_waypoint_count: int
    stable_frames: int
    waypoint_timeout_frames: int
    gripper_dwell_frames: int

    @property
    def planning_environment_clearance_m(self) -> float:
        clearance = self.minimum_environment_clearance_m + self.collision_model_uncertainty_m
        if clearance > 0.1:
            raise ValueError(
                "minimum environment clearance plus collision-model uncertainty "
                "cannot exceed 0.1 meters"
            )
        return clearance


def parse_franka_bound_transfer(request: dict[str, Any]) -> FrankaBoundTransferCommand:
    if request.get("protocol_version") != "lodge.external-task.v1":
        raise ValueError("unsupported Lodge external-task protocol")
    if request.get("task_type") != TASK_TYPE:
        raise ValueError("Franka bound-transfer runner received an unsupported task type")
    roles = request.get("roles")
    if not isinstance(roles, dict):
        raise ValueError("Franka bound-transfer roles must be an object")
    parameters = request.get("parameters")
    if not isinstance(parameters, dict):
        raise ValueError("Franka bound-transfer parameters must be an object")
    command = FrankaBoundTransferCommand(
        manipulator_entity_id=_single_role_id(roles, "manipulator"),
        payload_entity_id=_single_role_id(roles, "payload"),
        destination_entity_id=_single_role_id(roles, "destination"),
        settle_frames=_integer(
            parameters.get("settle_frames", 300),
            label="settle_frames",
            minimum=0,
            maximum=3_600,
        ),
        max_steps=_integer(
            parameters.get("max_steps", 1_200),
            label="max_steps",
            minimum=60,
            maximum=10_000,
        ),
        belief_tolerance_m=_number(
            parameters.get("belief_tolerance_m", 0.1),
            label="belief_tolerance_m",
            minimum=0.001,
            maximum=2.0,
        ),
        delivery_tolerance_m=_number(
            parameters.get("delivery_tolerance_m", 0.1),
            label="delivery_tolerance_m",
            minimum=0.001,
            maximum=0.5,
        ),
        grasp_retention_tolerance_m=_number(
            parameters.get("grasp_retention_tolerance_m", 0.03),
            label="grasp_retention_tolerance_m",
            minimum=0.001,
            maximum=0.1,
        ),
        maximum_reach_m=_number(
            parameters.get("maximum_reach_m", 0.85),
            label="maximum_reach_m",
            minimum=0.4,
            maximum=1.0,
        ),
        minimum_environment_clearance_m=_number(
            parameters.get("minimum_environment_clearance_m", 0.03),
            label="minimum_environment_clearance_m",
            minimum=0.0,
            maximum=0.1,
        ),
        collision_model_uncertainty_m=_number(
            parameters.get("collision_model_uncertainty_m", 0.0),
            label="collision_model_uncertainty_m",
            minimum=0.0,
            maximum=0.1,
        ),
        retreat_staging_offset_m=_bounded_vector(
            parameters.get("retreat_staging_offset_m", [0.0, 0.0, 0.5]),
            label="retreat_staging_offset_m",
            length=3,
            maximum_norm=0.85,
        ),
        orientation_staging_offset_m=_bounded_vector(
            parameters.get("orientation_staging_offset_m", [0.0, 0.0, 0.5]),
            label="orientation_staging_offset_m",
            length=3,
            maximum_norm=0.85,
        ),
        approach_direction=_normalized_vector(
            parameters.get("approach_direction", [0.0, 0.0, 1.0]),
            label="approach_direction",
            length=3,
        ),
        approach_distance_m=_number(
            parameters.get("approach_distance_m", 0.2),
            label="approach_distance_m",
            minimum=0.1,
            maximum=0.5,
        ),
        source_clearance_offset_m=_bounded_vector(
            parameters.get("source_clearance_offset_m", [0.0, 0.0, 0.2]),
            label="source_clearance_offset_m",
            length=3,
            maximum_norm=0.85,
        ),
        delivery_clearance_offset_m=_bounded_vector(
            parameters.get("delivery_clearance_offset_m", [0.0, 0.0, 0.2]),
            label="delivery_clearance_offset_m",
            length=3,
            maximum_norm=0.85,
        ),
        grasp_entry_offset_m=_bounded_vector(
            parameters.get("grasp_entry_offset_m", [0.0, 0.0, 0.02]),
            label="grasp_entry_offset_m",
            length=3,
            maximum_norm=0.15,
        ),
        post_grasp_offset_m=_bounded_vector(
            parameters.get("post_grasp_offset_m", [0.0, 0.0, 0.03]),
            label="post_grasp_offset_m",
            length=3,
            maximum_norm=0.15,
        ),
        grasp_offset_m=_bounded_vector(
            parameters.get("grasp_offset_m", [0.0, 0.0, 0.1]),
            label="grasp_offset_m",
            length=3,
            maximum_norm=0.25,
        ),
        grasp_orientation_candidates_wxyz=_normalized_vectors(
            parameters.get(
                "grasp_orientation_candidates_wxyz",
                [[0.0, 1.0, 0.0, 0.0]],
            ),
            label="grasp_orientation_candidates_wxyz",
            maximum_count=8,
        ),
        position_tolerance_m=_number(
            parameters.get("position_tolerance_m", 0.015),
            label="position_tolerance_m",
            minimum=0.001,
            maximum=0.05,
        ),
        orientation_tolerance_radians=_number(
            parameters.get("orientation_tolerance_radians", 0.08),
            label="orientation_tolerance_radians",
            minimum=0.01,
            maximum=0.25,
        ),
        maximum_joint_tracking_error_radians=_number(
            parameters.get("maximum_joint_tracking_error_radians", 0.05),
            label="maximum_joint_tracking_error_radians",
            minimum=0.001,
            maximum=0.5,
        ),
        maximum_joint_velocity_radians_per_second=_number(
            parameters.get("maximum_joint_velocity_radians_per_second", 0.5),
            label="maximum_joint_velocity_radians_per_second",
            minimum=0.05,
            maximum=2.0,
        ),
        maximum_joint_acceleration_radians_per_second_squared=_number(
            parameters.get("maximum_joint_acceleration_radians_per_second_squared", 1.0),
            label="maximum_joint_acceleration_radians_per_second_squared",
            minimum=0.1,
            maximum=5.0,
        ),
        insertion_waypoint_count=_integer(
            parameters.get("insertion_waypoint_count", 1),
            label="insertion_waypoint_count",
            minimum=1,
            maximum=20,
        ),
        delivery_waypoint_count=_integer(
            parameters.get("delivery_waypoint_count", 1),
            label="delivery_waypoint_count",
            minimum=1,
            maximum=20,
        ),
        stable_frames=_integer(
            parameters.get("stable_frames", 12),
            label="stable_frames",
            minimum=1,
            maximum=120,
        ),
        waypoint_timeout_frames=_integer(
            parameters.get("waypoint_timeout_frames", 360),
            label="waypoint_timeout_frames",
            minimum=30,
            maximum=1_800,
        ),
        gripper_dwell_frames=_integer(
            parameters.get("gripper_dwell_frames", 30),
            label="gripper_dwell_frames",
            minimum=1,
            maximum=300,
        ),
    )
    _ = command.planning_environment_clearance_m
    return command


def _single_role_id(roles: dict[str, Any], name: str) -> str:
    members = roles.get(name)
    if not isinstance(members, list) or len(members) != 1 or not isinstance(members[0], dict):
        raise ValueError(f"Franka bound transfer requires exactly one {name} role entity")
    entity_id = members[0].get("entity_id")
    if not isinstance(entity_id, str) or not entity_id:
        raise ValueError(f"Franka bound-transfer {name} role has no identity")
    return entity_id


def _integer(value: object, *, label: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be an integer between {minimum} and {maximum}")
    return value


def _number(value: object, *, label: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a number")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a number") from exc
    if not math.isfinite(number) or not minimum <= number <= maximum:
        raise ValueError(f"{label} must be between {minimum:g} and {maximum:g}")
    return number


def _bounded_vector(
    value: object, *, label: str, length: int, maximum_norm: float
) -> tuple[float, ...]:
    if not isinstance(value, list) or len(value) != length:
        raise ValueError(f"{label} must contain {length} numbers")
    try:
        vector = tuple(float(component) for component in value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must contain {length} numbers") from exc
    norm = math.sqrt(sum(component * component for component in vector))
    if not all(math.isfinite(component) for component in vector) or norm > maximum_norm:
        raise ValueError(f"{label} exceeds its {maximum_norm:g} meter bound")
    return vector


def _normalized_vector(value: object, *, label: str, length: int) -> tuple[float, ...]:
    vector = _bounded_vector(value, label=label, length=length, maximum_norm=1.001)
    norm = math.sqrt(sum(component * component for component in vector))
    if norm < 0.999:
        raise ValueError(f"{label} must be normalized")
    return tuple(component / norm for component in vector)


def _normalized_vectors(
    value: object, *, label: str, maximum_count: int
) -> tuple[tuple[float, float, float, float], ...]:
    if not isinstance(value, list) or not 1 <= len(value) <= maximum_count:
        raise ValueError(f"{label} must contain between 1 and {maximum_count} quaternions")
    candidates = tuple(
        _normalized_vector(candidate, label=f"{label}[{index}]", length=4)
        for index, candidate in enumerate(value)
    )
    if len(set(candidates)) != len(candidates):
        raise ValueError(f"{label} must not contain duplicate quaternions")
    return candidates


def reach_distance(base: list[float], target: list[float]) -> float:
    if len(base) != 3 or len(target) != 3:
        raise ValueError("reachability points must be three-dimensional")
    distance = math.dist(base, target)
    if not math.isfinite(distance):
        raise ValueError("reachability distance must be finite")
    return distance


def require_reachable(
    *,
    base: list[float],
    targets: dict[str, list[float]],
    maximum_reach_m: float,
) -> dict[str, float]:
    if not targets:
        raise ValueError("reachability requires at least one target")
    distances = {f"{name}_m": reach_distance(base, target) for name, target in targets.items()}
    unreachable = {name: value for name, value in distances.items() if value > maximum_reach_m}
    if unreachable:
        raise ValueError(f"Franka task exceeds configured reach: {unreachable}")
    return distances


__all__ = [
    "TASK_TYPE",
    "FrankaBoundTransferCommand",
    "parse_franka_bound_transfer",
    "reach_distance",
    "require_reachable",
]
