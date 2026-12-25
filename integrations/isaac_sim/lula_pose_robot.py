"""Lula inverse-kinematics adapter for the experimental Franka articulation."""

from __future__ import annotations

from typing import Any


class LulaPoseRobot:
    """Expose stable absolute-pose commands while preserving Franka controls."""

    def __init__(
        self,
        *,
        robot: Any,
        solver: Any,
        np_module: Any,
        end_effector_frame: str,
        position_tolerance_m: float,
        orientation_tolerance_radians: float,
    ) -> None:
        self._robot = robot
        self._solver = solver
        self._np = np_module
        self._end_effector_frame = end_effector_frame
        self._position_tolerance_m = position_tolerance_m
        self._orientation_tolerance_radians = orientation_tolerance_radians
        solver_joint_names = list(solver.get_joint_names())
        robot_joint_names = list(robot.dof_names)
        missing = [name for name in solver_joint_names if name not in robot_joint_names]
        if missing:
            raise RuntimeError(f"Lula joint names are absent from the articulation: {missing}")
        self._joint_indices = [robot_joint_names.index(name) for name in solver_joint_names]
        self._last_joint_targets = None
        self._reference_joint_positions = None
        self._last_ik_seed = None

    def get_current_state(self) -> Any:
        return self._robot.get_current_state()

    def set_end_effector_pose(self, *, position: Any, orientation: Any | None) -> None:
        current_joints = self._current_solver_joints()
        target_orientation = None if orientation is None else self._np.asarray(orientation)
        seeds = [("current", current_joints)]
        if self._reference_joint_positions is not None and not self._np.allclose(
            current_joints,
            self._reference_joint_positions,
        ):
            seeds.append(("reference", self._reference_joint_positions))
        success = False
        joint_targets = None
        attempted_seeds = []
        for seed_name, seed in seeds:
            attempted_seeds.append({"name": seed_name, "joints": seed.tolist()})
            joint_targets, success = self._solver.compute_inverse_kinematics(
                self._end_effector_frame,
                self._np.asarray(position),
                target_orientation,
                warm_start=seed,
                position_tolerance=self._position_tolerance_m,
                orientation_tolerance=self._orientation_tolerance_radians,
            )
            if success:
                self._last_ik_seed = seed_name
                break
        if not success:
            raise RuntimeError(
                "Lula could not solve the configured end-effector pose: "
                f"position={self._np.asarray(position).tolist()}, "
                f"orientation_wxyz="
                f"{None if target_orientation is None else target_orientation.tolist()}, "
                f"attempted_seeds={attempted_seeds}"
            )
        batched_targets = self._np.asarray(joint_targets).reshape(1, -1)
        self._last_joint_targets = batched_targets[0].copy()
        self._robot.set_dof_position_targets(
            batched_targets,
            dof_indices=self._joint_indices,
        )

    def capture_reference_pose(self) -> None:
        """Capture a known valid posture for deterministic secondary IK seeding."""
        self._reference_joint_positions = self._current_solver_joints().copy()

    def kinematic_alignment(self) -> dict[str, Any]:
        """Compare solver FK to the simulated end-effector pose at the same joint state."""
        solver_position, _solver_rotation = self._solver.compute_forward_kinematics(
            self._end_effector_frame,
            self._current_solver_joints(),
        )
        _joints, simulated_positions, _orientations = self._robot.get_current_state()
        simulated_position = simulated_positions[0]
        return {
            "solver_position_m": solver_position.tolist(),
            "simulated_position_m": simulated_position.tolist(),
            "position_error_m": float(self._np.linalg.norm(solver_position - simulated_position)),
            "joint_indices": list(self._joint_indices),
        }

    def control_diagnostics(self) -> dict[str, Any]:
        current = self._current_solver_joints()
        target = self._last_joint_targets
        solver_position, _solver_rotation = self._solver.compute_forward_kinematics(
            self._end_effector_frame,
            current,
        )
        _joints, simulated_positions, _orientations = self._robot.get_current_state()
        return {
            "current_joint_positions": current.tolist(),
            "last_joint_targets": None if target is None else target.tolist(),
            "maximum_joint_error": (
                None if target is None else float(self._np.max(self._np.abs(target - current)))
            ),
            "solver_position_m": solver_position.tolist(),
            "simulated_position_m": simulated_positions[0].tolist(),
            "feedback_position_error_m": float(
                self._np.linalg.norm(solver_position - simulated_positions[0])
            ),
            "last_ik_seed": self._last_ik_seed,
        }

    def _current_solver_joints(self) -> Any:
        current = self._robot.get_dof_positions().numpy()[0]
        return current[self._joint_indices]

    def close_gripper(self) -> None:
        self._robot.close_gripper()

    def open_gripper(self) -> None:
        self._robot.open_gripper()

    def reset_to_default_pose(self) -> None:
        self._robot.reset_to_default_pose()


__all__ = ["LulaPoseRobot"]
