from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from integrations.isaac_sim.bounded_pose_transfer import WaypointConvergenceError
from integrations.isaac_sim.cumotion_scene_planner import CollisionFreePlanError
from integrations.isaac_sim.planned_pose_transfer import (
    PlannedMotionLimits,
    PlannedPoseTransfer,
)


class _Robot:
    def __init__(self) -> None:
        self.position = np.asarray([[1.0, 2.0, 3.0]])
        self.orientation = np.asarray([[1.0, 0.0, 0.0, 0.0]])
        self.gripper: list[str] = []

    def get_current_state(self):
        return np.zeros((1, 2)), self.position, self.orientation

    def close_gripper(self) -> None:
        self.gripper.append("close")

    def open_gripper(self) -> None:
        self.gripper.append("open")

    def reset_to_default_pose(self) -> None:
        pass


class _Planner:
    def __init__(self, robot: _Robot) -> None:
        self.robot = robot
        self.plans: list[tuple[list[float], list[float] | None]] = []
        self.applied_times: list[float] = []

    def plan_to_pose(self, *, position_m, orientation_wxyz):
        position = np.asarray(position_m).tolist()
        orientation = None if orientation_wxyz is None else np.asarray(orientation_wxyz).tolist()
        self.plans.append((position, orientation))
        return SimpleNamespace(
            trajectory=object(),
            waypoint_count=3,
            duration_seconds=0.01,
            controlled_joint_names=("joint_1", "joint_2"),
            target_position=position,
            target_orientation=orientation,
        )

    def apply_target(self, motion, *, time_seconds: float) -> None:
        self.applied_times.append(time_seconds)
        self.robot.position = np.asarray([motion.target_position])
        if motion.target_orientation is not None:
            self.robot.orientation = np.asarray([motion.target_orientation])

    def maximum_joint_tracking_error(self) -> float | None:
        return 0.0


def test_executes_shared_transfer_plan_through_collision_aware_planner() -> None:
    robot = _Robot()
    planner = _Planner(robot)
    controller = PlannedPoseTransfer(
        robot=robot,
        planner=planner,
        np_module=np,
        pickup_position=[1.0, 2.0, 3.0],
        delivery_position=[4.0, 5.0, 6.0],
        retreat_staging_position=[0.75, 0.75, 0.75],
        orientation_staging_position=[0.5, 0.5, 0.5],
        approach_direction=(0.0, 1.0, 0.0),
        approach_distance_m=0.3,
        source_clearance_offset_m=(0.0, 0.0, 0.2),
        delivery_clearance_offset_m=(0.0, 0.0, 0.2),
        grasp_entry_offset_m=(0.0, 0.0, 0.02),
        post_grasp_offset_m=(0.0, 0.0, 0.04),
        grasp_orientation_candidates_wxyz=((0.5, 0.5, 0.5, -0.5),),
        limits=PlannedMotionLimits(0.02, 0.001, 0.01, 0.05, 1, 10, 1),
        insertion_waypoint_count=2,
        delivery_waypoint_count=2,
    )

    observed_alignment = False
    while controller.forward():
        if controller.phase_name == "align_to_grasp":
            observed_alignment = True
            assert controller.payload_proximity_allowed is True
            assert controller.grasp_active is False

    assert observed_alignment is True

    assert [position for position, _orientation in planner.plans] == [
        [0.75, 0.75, 0.75],
        [0.5, 0.5, 0.5],
        [0.5, 0.5, 0.5],
        [1.0, 2.3, 3.22],
        [1.0, 2.3, 3.02],
        [1.0, 2.15, 3.02],
        [1.0, 2.0, 3.02],
        [1.0, 2.0, 3.0],
        [1.0, 2.0, 3.04],
        [1.0, 2.3, 3.04],
        [1.0, 2.3, 3.2],
        [4.0, 5.0, 6.2],
        [4.0, 5.0, 6.1],
        [4.0, 5.0, 6.0],
        [4.0, 5.0, 6.2],
    ]
    assert planner.plans[0][1] is None
    assert planner.plans[1][1] is None
    assert planner.plans[2][1] == [0.5, 0.5, 0.5, -0.5]
    assert planner.plans[3][1] is None
    assert all(orientation == [0.5, 0.5, 0.5, -0.5] for _position, orientation in planner.plans[4:])
    assert robot.gripper == ["close", "open"]
    assert len(controller.planning_evidence) == 15
    assert controller.planning_evidence[0] == {
        "phase": "move_to_retreat_staging",
        "waypoint_count": 3,
        "duration_seconds": 0.01,
        "controlled_joint_names": ["joint_1", "joint_2"],
        "maximum_joint_tracking_error_radians": 0.0,
        "tracking_stall_frames": 0,
    }


def test_holds_trajectory_time_until_joint_tracking_recovers() -> None:
    robot = _Robot()
    planner = _Planner(robot)
    tracking_errors = iter([0.2, 0.01])
    planner.maximum_joint_tracking_error = lambda: next(tracking_errors)
    controller = PlannedPoseTransfer(
        robot=robot,
        planner=planner,
        np_module=np,
        pickup_position=[1.0, 2.0, 3.0],
        delivery_position=[4.0, 5.0, 6.0],
        retreat_staging_position=[0.75, 0.75, 0.75],
        orientation_staging_position=[0.5, 0.5, 0.5],
        approach_direction=(0.0, 1.0, 0.0),
        approach_distance_m=0.3,
        source_clearance_offset_m=(0.0, 0.0, 0.2),
        delivery_clearance_offset_m=(0.0, 0.0, 0.2),
        grasp_entry_offset_m=(0.0, 0.0, 0.02),
        post_grasp_offset_m=(0.0, 0.0, 0.04),
        grasp_orientation_candidates_wxyz=((0.5, 0.5, 0.5, -0.5),),
        limits=PlannedMotionLimits(0.02, 0.001, 0.01, 0.05, 10, 20, 1),
    )

    controller.forward()
    controller.forward()
    controller.forward()

    assert planner.applied_times == [0.0, 0.0, 0.01]
    assert controller.planning_evidence[0]["tracking_stall_frames"] == 1
    assert controller.planning_evidence[0]["maximum_joint_tracking_error_radians"] == pytest.approx(
        0.2
    )


@pytest.mark.parametrize("rejection_outcome", ["planning_rejected", "physics_rejected"])
def test_selects_first_feasible_grasp_candidate_and_preserves_rejections(
    rejection_outcome: str,
) -> None:
    robot = _Robot()
    planner = _Planner(robot)
    original_plan = planner.plan_to_pose

    def plan_to_pose(*, position_m, orientation_wxyz):
        if orientation_wxyz is not None and np.asarray(orientation_wxyz).tolist() == [
            1.0,
            0.0,
            0.0,
            0.0,
        ]:
            raise CollisionFreePlanError("candidate blocked")
        return original_plan(position_m=position_m, orientation_wxyz=orientation_wxyz)

    planner.plan_to_pose = plan_to_pose
    controller = PlannedPoseTransfer(
        robot=robot,
        planner=planner,
        np_module=np,
        pickup_position=[1.0, 2.0, 3.0],
        delivery_position=[4.0, 5.0, 6.0],
        retreat_staging_position=[0.75, 0.75, 0.75],
        orientation_staging_position=[0.5, 0.5, 0.5],
        approach_direction=(0.0, 1.0, 0.0),
        approach_distance_m=0.3,
        source_clearance_offset_m=(0.0, 0.0, 0.2),
        delivery_clearance_offset_m=(0.0, 0.0, 0.2),
        grasp_entry_offset_m=(0.0, 0.0, 0.02),
        post_grasp_offset_m=(0.0, 0.0, 0.04),
        grasp_orientation_candidates_wxyz=(
            (1.0, 0.0, 0.0, 0.0),
            (0.5, 0.5, 0.5, -0.5),
            (0.0, 1.0, 0.0, 0.0),
        ),
        limits=PlannedMotionLimits(0.02, 0.001, 0.01, 0.05, 1, 10, 1),
    )

    while controller.phase_name != "orient_at_staging":
        controller.forward()
    controller.forward()

    evidence = controller.planning_evidence[-1]
    assert evidence["grasp_candidate_index"] == 1
    assert evidence["grasp_orientation_wxyz"] == [0.5, 0.5, 0.5, -0.5]
    assert evidence["candidate_rejections"] == [
        {
            "candidate_index": 0,
            "orientation_wxyz": [1.0, 0.0, 0.0, 0.0],
            "error": "candidate blocked",
        }
    ]
    assert (
        controller.reject_current_candidate(outcome=rejection_outcome, reason={"clearance_m": 0.01})
        is True
    )
    assert controller.phase_name == "move_to_retreat_staging"
    assert controller.candidate_trials[-1] == {
        "candidate_index": 1,
        "orientation_wxyz": [0.5, 0.5, 0.5, -0.5],
        "outcome": rejection_outcome,
        "reason": {"clearance_m": 0.01},
    }


def test_failure_preserves_actual_target_and_plan_diagnostics() -> None:
    robot = _Robot()
    planner = _Planner(robot)
    controller = PlannedPoseTransfer(
        robot=robot,
        planner=planner,
        np_module=np,
        pickup_position=[1.0, 2.0, 3.0],
        delivery_position=[4.0, 5.0, 6.0],
        retreat_staging_position=[0.75, 0.75, 0.75],
        orientation_staging_position=[0.5, 0.5, 0.5],
        approach_direction=(0.0, 1.0, 0.0),
        approach_distance_m=0.3,
        source_clearance_offset_m=(0.0, 0.0, 0.2),
        delivery_clearance_offset_m=(0.0, 0.0, 0.2),
        grasp_entry_offset_m=(0.0, 0.0, 0.02),
        post_grasp_offset_m=(0.0, 0.0, 0.04),
        grasp_orientation_candidates_wxyz=((0.5, 0.5, 0.5, -0.5),),
        limits=PlannedMotionLimits(0.001, 0.001, 0.01, 0.05, 1, 1, 1),
    )
    planner.apply_target = lambda _motion, *, time_seconds: None

    with pytest.raises(WaypointConvergenceError) as failure:
        controller.forward()

    message = str(failure.value)
    assert "actual_position=[1.0, 2.0, 3.0]" in message
    assert "target_position=[0.75, 0.75, 0.75]" in message
    assert "target_orientation_wxyz=None" in message
    assert "planned_duration_seconds=0.010000" in message
    assert "planned_waypoint_count=3" in message
    assert "tracking_evidence=" in message
    assert "planner_control=None" in message


def test_planning_failure_preserves_semantic_phase() -> None:
    robot = _Robot()
    planner = _Planner(robot)
    planner.plan_to_pose = lambda **_kwargs: (_ for _ in ()).throw(
        CollisionFreePlanError("target_position_m=[0.5, 0.5, 0.5]")
    )
    controller = PlannedPoseTransfer(
        robot=robot,
        planner=planner,
        np_module=np,
        pickup_position=[1.0, 2.0, 3.0],
        delivery_position=[4.0, 5.0, 6.0],
        retreat_staging_position=[0.75, 0.75, 0.75],
        orientation_staging_position=[0.5, 0.5, 0.5],
        approach_direction=(0.0, 1.0, 0.0),
        approach_distance_m=0.3,
        source_clearance_offset_m=(0.0, 0.0, 0.2),
        delivery_clearance_offset_m=(0.0, 0.0, 0.2),
        grasp_entry_offset_m=(0.0, 0.0, 0.02),
        post_grasp_offset_m=(0.0, 0.0, 0.04),
        grasp_orientation_candidates_wxyz=((0.5, 0.5, 0.5, -0.5),),
        limits=PlannedMotionLimits(0.02, 0.001, 0.01, 0.05, 1, 10, 1),
    )

    with pytest.raises(CollisionFreePlanError) as failure:
        controller.forward()

    assert str(failure.value) == (
        "phase='move_to_retreat_staging'; target_position_m=[0.5, 0.5, 0.5]"
    )
