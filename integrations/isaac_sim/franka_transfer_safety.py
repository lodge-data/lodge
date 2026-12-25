"""Safety evidence helpers for physics-backed Franka candidate trials."""

from __future__ import annotations

import math
from typing import Any

try:
    from .franka_grasp import contact_diagnostics, physical_grasp_state, rigid_pose
except ImportError:
    from franka_grasp import contact_diagnostics, physical_grasp_state, rigid_pose


def noncontact_proximity(contacts: list[dict[str, Any]]) -> bool:
    """Return true only when every report is separated and carries no impulse."""
    if not contacts:
        return False
    points = [point for contact in contacts for point in contact.get("contact_points", [])]
    if not points:
        return False
    for point in points:
        separation = point.get("separation_m")
        impulse = point.get("impulse")
        if (
            isinstance(separation, bool)
            or not isinstance(separation, (int, float))
            or not math.isfinite(float(separation))
            or float(separation) <= 0.0
            or not isinstance(impulse, list)
            or len(impulse) != 3
        ):
            return False
        try:
            magnitude = math.sqrt(sum(float(component) ** 2 for component in impulse))
        except (TypeError, ValueError):
            return False
        if not math.isfinite(magnitude) or magnitude > 1e-9:
            return False
    return True


def unsafe_contact_error(
    *,
    contacts: list[dict[str, Any]],
    controller: Any,
    stage: Any,
    robot: Any,
    payload_rigid: Any,
    motion_planner: Any,
) -> RuntimeError:
    end_effector_position, end_effector_orientation = controller.current_pose()
    return RuntimeError(
        "Franka transfer stopped at the first unsafe contact: "
        f"contacts={contact_diagnostics(contacts, include_samples=True)}, "
        f"motion_state={{'phase': {controller.phase_index}, "
        f"'phase_name': {controller.phase_name!r}, "
        f"'target_position_m': {controller.current_target()}, "
        f"'end_effector_position_m': {end_effector_position}, "
        f"'end_effector_orientation_wxyz': {end_effector_orientation}, "
        f"'payload_position_m': {rigid_pose(payload_rigid)[0]}, "
        f"'grasp_geometry': {physical_grasp_state(stage, robot, payload_rigid)}, "
        f"'planner_control': {motion_planner.control_diagnostics()}, "
        f"'candidate_trials': {controller.candidate_trials}}}"
    )


def frame_budget_error(maximum_frames: int, controller: Any, motion_planner: Any) -> RuntimeError:
    """Explain which candidate and motion phase exhausted the operation budget."""
    end_effector_position, end_effector_orientation = controller.current_pose()
    return RuntimeError(
        f"Franka bound transfer exceeded its {maximum_frames}-frame budget: "
        f"motion_state={{'phase': {controller.phase_index}, "
        f"'phase_name': {controller.phase_name!r}, "
        f"'target_position_m': {controller.current_target()}, "
        f"'end_effector_position_m': {end_effector_position}, "
        f"'end_effector_orientation_wxyz': {end_effector_orientation}, "
        f"'planner_control': {motion_planner.control_diagnostics()}, "
        f"'candidate_trials': {controller.candidate_trials}}}"
    )


def planning_candidate_error(
    *, failure: Exception, controller: Any, motion_planner: Any
) -> RuntimeError:
    """Preserve every rejected candidate when no collision-free plan remains."""
    return RuntimeError(
        f"Franka transfer exhausted its grasp candidates: failure={failure}, "
        f"phase={controller.phase_name!r}, target_position_m={controller.current_target()}, "
        f"planner_control={motion_planner.control_diagnostics()}, "
        f"candidate_trials={controller.candidate_trials}"
    )


__all__ = [
    "frame_budget_error",
    "noncontact_proximity",
    "planning_candidate_error",
    "unsafe_contact_error",
]
