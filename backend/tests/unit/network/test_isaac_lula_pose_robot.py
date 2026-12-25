from __future__ import annotations

import numpy as np
import pytest

from integrations.isaac_sim.lula_pose_robot import LulaPoseRobot


class Robot:
    def __init__(self) -> None:
        self.targets = None
        self.dof_names = [f"joint_{index}" for index in range(7)] + ["finger_1", "finger_2"]

    def get_dof_positions(self):
        class Value:
            def numpy(self):
                return np.asarray([[1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 0.04, 0.04]])

        return Value()

    def set_dof_position_targets(self, targets, *, dof_indices) -> None:
        self.targets = (targets.tolist(), dof_indices)

    def get_current_state(self):
        return (
            self.get_dof_positions().numpy(),
            np.asarray([[0.1, 0.2, 0.3]]),
            np.asarray([[1.0, 0.0, 0.0, 0.0]]),
        )


class Solver:
    def __init__(self, *, success: bool | list[bool]) -> None:
        self.success = success if isinstance(success, list) else [success]
        self.call = None
        self.calls = []

    def get_joint_names(self):
        return [f"joint_{index}" for index in range(7)]

    def compute_inverse_kinematics(self, frame, position, orientation, **kwargs):
        self.call = (
            frame,
            position.tolist(),
            None if orientation is None else orientation.tolist(),
            kwargs,
        )
        self.calls.append(self.call)
        success = self.success[min(len(self.calls) - 1, len(self.success) - 1)]
        return np.arange(7, dtype=float), success

    def compute_forward_kinematics(self, frame, joints):
        assert frame == "right_gripper"
        assert joints.tolist() == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]
        return np.asarray([0.1, 0.2, 0.3]), np.eye(3)


def adapter(*, success: bool | list[bool] = True) -> tuple[LulaPoseRobot, Robot, Solver]:
    robot = Robot()
    solver = Solver(success=success)
    return (
        LulaPoseRobot(
            robot=robot,
            solver=solver,
            np_module=np,
            end_effector_frame="right_gripper",
            position_tolerance_m=0.01,
            orientation_tolerance_radians=0.05,
        ),
        robot,
        solver,
    )


def test_solves_absolute_pose_from_current_joint_warm_start() -> None:
    pose_robot, robot, solver = adapter()

    pose_robot.set_end_effector_pose(
        position=np.asarray([0.1, 0.2, 0.3]),
        orientation=np.asarray([1.0, 0.0, 0.0, 0.0]),
    )

    assert robot.targets == ([[0.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0]], list(range(7)))
    assert solver.call[0:3] == (
        "right_gripper",
        [0.1, 0.2, 0.3],
        [1.0, 0.0, 0.0, 0.0],
    )
    assert solver.call[3]["warm_start"].tolist() == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]


def test_rejects_unsolved_pose_without_setting_joint_targets() -> None:
    pose_robot, robot, _solver = adapter(success=False)

    with pytest.raises(RuntimeError, match="Lula could not solve"):
        pose_robot.set_end_effector_pose(
            position=np.asarray([0.1, 0.2, 0.3]),
            orientation=np.asarray([1.0, 0.0, 0.0, 0.0]),
        )

    assert robot.targets is None


def test_retries_unsolved_pose_from_captured_reference_posture() -> None:
    pose_robot, robot, solver = adapter(success=[False, True])
    pose_robot.capture_reference_pose()
    original_positions = robot.get_dof_positions

    def moved_positions():
        class Value:
            def numpy(self):
                return np.asarray([[2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 0.04, 0.04]])

        return Value()

    robot.get_dof_positions = moved_positions
    pose_robot.set_end_effector_pose(
        position=np.asarray([0.1, 0.2, 0.3]),
        orientation=np.asarray([1.0, 0.0, 0.0, 0.0]),
    )
    robot.get_dof_positions = original_positions

    assert len(solver.calls) == 2
    assert solver.calls[0][3]["warm_start"].tolist() == [2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0]
    assert solver.calls[1][3]["warm_start"].tolist() == [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0]
    assert robot.targets is not None
    assert pose_robot.control_diagnostics()["last_ik_seed"] == "reference"


def test_supports_position_only_staging_solution() -> None:
    pose_robot, robot, solver = adapter()

    pose_robot.set_end_effector_pose(position=np.asarray([0.1, 0.2, 0.3]), orientation=None)

    assert solver.call[2] is None
    assert robot.targets is not None


def test_reports_solver_to_simulation_alignment() -> None:
    pose_robot, _robot, _solver = adapter()

    alignment = pose_robot.kinematic_alignment()

    assert alignment["position_error_m"] == 0.0
    assert alignment["joint_indices"] == list(range(7))


def test_rejects_solver_joint_absent_from_articulation() -> None:
    robot = Robot()
    robot.dof_names.remove("joint_6")

    with pytest.raises(RuntimeError, match="joint_6"):
        LulaPoseRobot(
            robot=robot,
            solver=Solver(success=True),
            np_module=np,
            end_effector_frame="right_gripper",
            position_tolerance_m=0.01,
            orientation_tolerance_radians=0.05,
        )
