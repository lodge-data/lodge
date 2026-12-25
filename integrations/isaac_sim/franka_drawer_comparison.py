"""Controlled-experiment attestation for interchangeable Franka drawer motion."""

from __future__ import annotations

import hashlib
from typing import Sequence

try:
    from .franka_drawer_contract import FrankaDrawerSpec
    from .motion_policy_evidence import canonical_json
except ImportError:
    from franka_drawer_contract import FrankaDrawerSpec
    from motion_policy_evidence import canonical_json

COMPARISON_CONTROL_SCHEMA = "lodge.external-task-comparison-control.v1"
COMPARISON_MANIFEST_SCHEMA = "lodge.franka-drawer-comparison-manifest.v1"
_DIMENSION_NAMES = (
    "task_contract",
    "initial_state",
    "world_materialization",
    "physics_contract",
    "collision_contract",
    "sensor_contract",
    "timing_contract",
    "safety_contract",
    "acceptance_contract",
)


def build_franka_drawer_comparison_manifest(
    *,
    spec: FrankaDrawerSpec,
    world_snapshot: dict[str, str],
    root_frame_entity_id: str,
    role_entity_ids: dict[str, str],
    entity_transforms: dict[str, dict[str, list[float]]],
    requested_opening_m: float,
    initial_opening_m: float,
    initial_joint_positions: Sequence[float],
    joint_names: Sequence[str],
    lower_limits: Sequence[float],
    upper_limits: Sequence[float],
    maximum_velocities: Sequence[float],
    cabinet_asset_sha256: str,
    site_model_source_sha256: str,
    instantiated_entity_ids: Sequence[str],
    skipped_entity_ids: Sequence[str],
    static_collider_count: int,
    isaac_version: Sequence[str],
    physics_dt_seconds: float,
    decimation: int,
) -> dict[str, object]:
    """Expose every controlled dimension while excluding controller identity."""

    safety = {
        "joint_names": list(joint_names),
        "lower_limits": list(lower_limits),
        "upper_limits": list(upper_limits),
        "maximum_velocities": list(maximum_velocities),
        "arm_position_tolerance_radians": spec.arm_position_tolerance_radians,
        "gripper_position_tolerance_m": spec.gripper_position_tolerance_m,
        "arm_target_limit_overshoot_radians": spec.arm_target_limit_overshoot_radians,
        "gripper_target_limit_overshoot_m": spec.gripper_target_limit_overshoot_m,
    }
    return {
        "schema": COMPARISON_MANIFEST_SCHEMA,
        "task_contract": {
            "roles": {
                "manipulator": spec.manipulator_role,
                "cabinet": spec.cabinet_role,
                "drawer": spec.drawer_role,
                "target": spec.target_role,
            },
            "role_entity_ids": role_entity_ids,
            "requested_opening_m": requested_opening_m,
        },
        "initial_state": {
            "world_snapshot": world_snapshot,
            "root_frame_entity_id": root_frame_entity_id,
            "entity_transforms": entity_transforms,
            "initial_opening_m": initial_opening_m,
            "initial_joint_positions": list(initial_joint_positions),
        },
        "world_materialization": {
            "cabinet_asset_sha256": cabinet_asset_sha256,
            "site_model_source_sha256": site_model_source_sha256,
            "instantiated_entity_ids": sorted(instantiated_entity_ids),
            "skipped_entity_ids": sorted(skipped_entity_ids),
        },
        "physics_contract": {
            "isaac_version": list(isaac_version),
            "physics_device": "cuda:0",
            "physics_dt_seconds": physics_dt_seconds,
        },
        "collision_contract": {
            "cabinet_asset_sha256": cabinet_asset_sha256,
            "site_model_source_sha256": site_model_source_sha256,
            "static_collider_count": static_collider_count,
        },
        "sensor_contract": {
            "observation_schema": "lodge.external-task-observation.v1",
            "observed_entity_id": role_entity_ids["drawer"],
            "frame_entity_id": root_frame_entity_id,
            "observation_interval_steps": spec.observation_interval_steps,
        },
        "timing_contract": {
            "maximum_physics_steps": spec.maximum_physics_steps,
            "policy_decimation": decimation,
            "physics_dt_seconds": physics_dt_seconds,
        },
        "safety_contract": safety,
        "acceptance_contract": {
            "criterion": "final_opening_m + goal_tolerance_m >= requested_opening_m",
            "requested_opening_m": requested_opening_m,
            "goal_tolerance_m": spec.goal_tolerance_m,
            "metrics": ["goal_error_m", "duration_seconds"],
        },
    }


def comparison_control_from_manifest(value: object) -> dict[str, str]:
    """Independently hash one inspectable controlled-experiment manifest."""

    if (
        not isinstance(value, dict)
        or set(value) != {"schema", *_DIMENSION_NAMES}
        or value.get("schema") != COMPARISON_MANIFEST_SCHEMA
        or any(not isinstance(value.get(name), dict) for name in _DIMENSION_NAMES)
    ):
        raise ValueError("Franka drawer comparison manifest is malformed")
    return {
        "schema": COMPARISON_CONTROL_SCHEMA,
        **{
            f"{name}_sha256": hashlib.sha256(canonical_json(value[name])).hexdigest()
            for name in _DIMENSION_NAMES
        },
    }


__all__ = [
    "COMPARISON_CONTROL_SCHEMA",
    "COMPARISON_MANIFEST_SCHEMA",
    "build_franka_drawer_comparison_manifest",
    "comparison_control_from_manifest",
]
