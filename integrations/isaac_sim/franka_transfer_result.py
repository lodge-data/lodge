"""Result assembly for a governed Franka physical transfer."""

from __future__ import annotations

from typing import Any, Sequence

try:
    from .motion_policy_evidence import write_json_artifact
except ImportError:
    from motion_policy_evidence import write_json_artifact


def write_spatial_outcome_artifact(task_root: Any, outcome: dict[str, Any]) -> dict[str, Any]:
    return write_json_artifact(task_root, "spatial-outcome.json", outcome)


def build_franka_transfer_result(
    *,
    command: Any,
    reachability: dict[str, Any],
    controller: Any,
    steps: int,
    payload_contact_reports: int,
    finger_pad_material: dict[str, Any],
    forbidden_contact_reports: int,
    environment_proximity_reports: int,
    phase_checkpoints: list[dict[str, Any]],
    final_payload_position_m: list[float],
    final_delivery_error_m: float,
    isaac_version: Sequence[Any],
    output_artifacts: list[dict[str, Any]],
) -> dict[str, Any]:
    return {
        "controller": "FrankaBoundTransfer",
        "manipulator_entity_id": command.manipulator_entity_id,
        "payload_entity_id": command.payload_entity_id,
        "destination_entity_id": command.destination_entity_id,
        "reachability": reachability,
        "motion_planning": {
            "planner": "cuMotionGraphBasedMotionPlanner",
            "control_frame": "panda_hand",
            "minimum_environment_clearance_m": command.minimum_environment_clearance_m,
            "collision_model_uncertainty_m": command.collision_model_uncertainty_m,
            "planning_environment_clearance_m": command.planning_environment_clearance_m,
            "phases": controller.planning_evidence,
            "candidate_trials": controller.candidate_trials,
        },
        "steps": steps,
        "payload_contact_reports": payload_contact_reports,
        "finger_pad_material": finger_pad_material,
        "forbidden_contact_reports": forbidden_contact_reports,
        "environment_proximity_reports": environment_proximity_reports,
        "phase_checkpoints": phase_checkpoints,
        "final_payload_position_m": final_payload_position_m,
        "final_delivery_error_m": final_delivery_error_m,
        "execution_metrics": {
            "goal_error_m": final_delivery_error_m,
            "duration_seconds": steps / 60.0,
            "forbidden_contact_count": forbidden_contact_reports,
        },
        "isaac_version": list(isaac_version),
        "physics_device": "cpu",
        "gpu_dynamics": False,
        "physics_dt_seconds": 1.0 / 60.0,
        "spatial_outcome_artifact": "spatial-outcome.json",
        "output_artifacts": output_artifacts,
    }


__all__ = ["build_franka_transfer_result", "write_spatial_outcome_artifact"]
