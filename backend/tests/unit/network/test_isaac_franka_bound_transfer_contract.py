from __future__ import annotations

import math

import numpy as np
import pytest

from backend.tests.support.isaac_contained_retrieval_helpers import (
    FRANKA_GRIPPER_MAX_WIDTH_M,
    FRIDGE_CUP_DIMENSIONS_M,
)
from integrations.isaac_sim.bounded_pose_transfer import (
    BoundedPoseTransfer,
    MotionLimits,
    WaypointConvergenceError,
)
from integrations.isaac_sim.franka_bound_transfer_contract import (
    TASK_TYPE,
    parse_franka_bound_transfer,
    reach_distance,
    require_reachable,
)
from integrations.isaac_sim.franka_grasp import (
    classify_environment_report,
    classify_payload_report,
    classify_robot_contact,
    contact_diagnostics,
    relative_position,
    retained_offset_in_tool_frame,
    retention_diagnostics,
    retention_error_m,
    retention_exceeds_tolerance,
)
from integrations.isaac_sim.franka_transfer_safety import (
    noncontact_proximity,
    planning_candidate_error,
)


def request() -> dict:
    return {
        "protocol_version": "lodge.external-task.v1",
        "task_type": TASK_TYPE,
        "roles": {
            "manipulator": [{"entity_id": "robot"}],
            "payload": [{"entity_id": "payload"}],
            "destination": [{"entity_id": "destination"}],
        },
        "parameters": {},
    }


def test_parses_bounded_defaults() -> None:
    command = parse_franka_bound_transfer(request())

    assert command.manipulator_entity_id == "robot"
    assert command.payload_entity_id == "payload"
    assert command.destination_entity_id == "destination"
    assert command.maximum_reach_m == 0.85
    assert command.minimum_environment_clearance_m == 0.03
    assert command.collision_model_uncertainty_m == 0.0
    assert command.retreat_staging_offset_m == (0.0, 0.0, 0.5)
    assert command.orientation_staging_offset_m == (0.0, 0.0, 0.5)
    assert command.planning_environment_clearance_m == 0.03
    assert command.grasp_retention_tolerance_m == 0.03
    assert command.max_steps == 1_200
    assert command.approach_direction == (0.0, 0.0, 1.0)
    assert command.grasp_offset_m == (0.0, 0.0, 0.1)
    assert command.grasp_entry_offset_m == (0.0, 0.0, 0.02)
    assert command.post_grasp_offset_m == (0.0, 0.0, 0.03)
    assert command.source_clearance_offset_m == (0.0, 0.0, 0.2)
    assert command.delivery_clearance_offset_m == (0.0, 0.0, 0.2)
    assert command.grasp_orientation_candidates_wxyz == ((0.0, 1.0, 0.0, 0.0),)
    assert command.maximum_joint_tracking_error_radians == 0.05
    assert command.maximum_joint_velocity_radians_per_second == 0.5
    assert command.maximum_joint_acceleration_radians_per_second_squared == 1.0
    assert command.insertion_waypoint_count == 1
    assert command.delivery_waypoint_count == 1


def test_acceptance_payload_fits_between_parallel_fingers() -> None:
    assert max(FRIDGE_CUP_DIMENSIONS_M[:2]) < FRANKA_GRIPPER_MAX_WIDTH_M


def test_parses_normalized_side_entry_grasp_frame() -> None:
    payload = request()
    payload["parameters"] = {
        "approach_direction": [0.0, 1.0, 0.0],
        "approach_distance_m": 0.3,
        "grasp_offset_m": [0.0, 0.0, 0.03],
        "grasp_orientation_candidates_wxyz": [[0.5, 0.5, 0.5, -0.5]],
    }

    command = parse_franka_bound_transfer(payload)

    assert command.approach_direction == (0.0, 1.0, 0.0)
    assert command.approach_distance_m == 0.3
    assert command.grasp_offset_m == (0.0, 0.0, 0.03)


def test_rejects_duplicate_grasp_orientation_candidates() -> None:
    payload = request()
    payload["parameters"] = {
        "grasp_orientation_candidates_wxyz": [
            [0.0, 1.0, 0.0, 0.0],
            [0.0, 1.0, 0.0, 0.0],
        ]
    }

    with pytest.raises(ValueError, match="duplicate"):
        parse_franka_bound_transfer(payload)


def test_candidate_retry_requires_separated_zero_impulse_reports() -> None:
    contact = {
        "contact_points": [
            {"separation_m": 0.01, "impulse": [0.0, 0.0, 0.0]},
        ]
    }

    assert noncontact_proximity([contact]) is True
    contact["contact_points"][0]["impulse"] = [0.01, 0.0, 0.0]
    assert noncontact_proximity([contact]) is False
    contact["contact_points"][0] = {
        "separation_m": -0.001,
        "impulse": [0.0, 0.0, 0.0],
    }
    assert noncontact_proximity([contact]) is False


def test_final_planning_failure_preserves_candidate_evidence() -> None:
    class Controller:
        phase_name = "move_to_pregrasp"
        candidate_trials = [{"candidate_index": 0, "outcome": "planning_rejected"}]

        def current_target(self):
            return [1.0, 2.0, 3.0]

    class Planner:
        def control_diagnostics(self):
            return {"tool_frame": "hand"}

    error = planning_candidate_error(
        failure=RuntimeError("blocked"),
        controller=Controller(),
        motion_planner=Planner(),
    )

    assert "blocked" in str(error)
    assert "planning_rejected" in str(error)


@pytest.mark.parametrize("role", ["manipulator", "payload", "destination"])
def test_requires_exactly_one_entity_per_role(role: str) -> None:
    payload = request()
    payload["roles"][role] = []

    with pytest.raises(ValueError, match="requires exactly one"):
        parse_franka_bound_transfer(payload)


@pytest.mark.parametrize(
    ("parameter", "value"),
    [
        ("settle_frames", -1),
        ("max_steps", 10_001),
        ("belief_tolerance_m", True),
        ("delivery_tolerance_m", 0.501),
        ("grasp_retention_tolerance_m", 0.101),
        ("maximum_reach_m", 1.01),
        ("minimum_environment_clearance_m", 0.101),
        ("collision_model_uncertainty_m", 0.101),
        ("retreat_staging_offset_m", [0.0, 0.0, 0.86]),
        ("orientation_staging_offset_m", [0.0, 0.0, 0.86]),
        ("source_clearance_offset_m", [0.0, 0.0, 0.86]),
        ("delivery_clearance_offset_m", [0.0, 0.0, 0.86]),
        ("approach_direction", [0.0, 0.0, 0.0]),
        ("approach_distance_m", 0.51),
        ("grasp_offset_m", [0.3, 0.0, 0.0]),
        ("grasp_entry_offset_m", [0.0, 0.0, 0.16]),
        ("post_grasp_offset_m", [0.0, 0.0, 0.16]),
        ("grasp_orientation_candidates_wxyz", [[0.0, 0.0, 0.0, 0.0]]),
        ("maximum_joint_tracking_error_radians", 0.501),
        ("maximum_joint_velocity_radians_per_second", 2.01),
        ("maximum_joint_acceleration_radians_per_second_squared", 5.01),
        ("insertion_waypoint_count", 21),
        ("delivery_waypoint_count", 21),
    ],
)
def test_rejects_unbounded_parameters(parameter: str, value: object) -> None:
    payload = request()
    payload["parameters"][parameter] = value

    with pytest.raises(ValueError):
        parse_franka_bound_transfer(payload)


def test_reach_distance_uses_world_coordinates() -> None:
    assert reach_distance([1.0, 2.0, 3.0], [1.3, 2.4, 3.0]) == pytest.approx(0.5)


def test_reach_gate_includes_deepest_grasp_waypoint() -> None:
    with pytest.raises(ValueError, match="grasp_m"):
        require_reachable(
            base=[0.0, 0.0, 0.0],
            targets={
                "orientation_staging": [0.1, 0.0, 0.0],
                "pregrasp": [0.5, 0.0, 0.0],
                "grasp": [0.9, 0.0, 0.0],
                "delivery": [0.4, 0.0, 0.0],
            },
            maximum_reach_m=0.85,
        )


def test_reach_gate_checks_clearance_waypoints() -> None:
    with pytest.raises(ValueError, match="stage_exterior_clearance_m"):
        require_reachable(
            base=[0.0, 0.0, 0.0],
            targets={
                "grasp": [0.8, 0.0, 0.0],
                "stage_exterior_clearance": [0.9, 0.0, 0.0],
            },
            maximum_reach_m=0.85,
        )


def test_waypoint_transfer_requires_convergence_and_uses_clearance() -> None:
    class Robot:
        def __init__(self) -> None:
            self.moves: list[list[float]] = []
            self.gripper: list[str] = []
            self.position = np.asarray([[1.0, 2.0, 3.0]])
            self.orientation = np.asarray([[1.0, 0.0, 0.0, 0.0]])

        def get_current_state(self):
            return np.zeros((1, 9)), self.position, self.orientation

        def set_end_effector_pose(self, *, position, orientation) -> None:
            self.moves.append(position.tolist())
            if orientation is not None:
                assert orientation.tolist() == [0.5, 0.5, 0.5, -0.5]
            self.position = np.asarray([position])
            if orientation is not None:
                self.orientation = np.asarray([orientation])

        def close_gripper(self) -> None:
            self.gripper.append("close")

        def open_gripper(self) -> None:
            self.gripper.append("open")

        def reset_to_default_pose(self) -> None:
            pass

    robot = Robot()
    controller = BoundedPoseTransfer(
        robot=robot,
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
        grasp_orientation_wxyz=(0.5, 0.5, 0.5, -0.5),
        limits=MotionLimits(10.0, 3.0, 0.001, 0.01, 1, 10, 1),
    )

    while controller.forward():
        pass

    assert robot.moves == [
        [0.75, 0.75, 0.75],
        [0.5, 0.5, 0.5],
        [0.5, 0.5, 0.5],
        [1.0, 2.3, 3.22],
        [1.0, 2.3, 3.02],
        [1.0, 2.0, 3.02],
        [1.0, 2.0, 3.0],
        [1.0, 2.0, 3.04],
        [1.0, 2.3, 3.04],
        [1.0, 2.3, 3.2],
        [4.0, 5.0, 6.2],
        [4.0, 5.0, 6.0],
        [4.0, 5.0, 6.2],
    ]
    assert robot.gripper == ["close", "open"]


def test_waypoint_transfer_fails_instead_of_advancing_on_missed_pose() -> None:
    class StuckRobot:
        def get_current_state(self):
            return np.zeros((1, 9)), np.zeros((1, 3)), np.asarray([[1.0, 0.0, 0.0, 0.0]])

        def set_end_effector_pose(self, *, position, orientation) -> None:
            pass

    controller = BoundedPoseTransfer(
        robot=StuckRobot(),
        np_module=np,
        pickup_position=[1.0, 0.0, 0.0],
        delivery_position=[0.0, 1.0, 0.0],
        retreat_staging_position=[0.0, 0.0, 0.0],
        orientation_staging_position=[0.0, 0.0, 0.0],
        approach_direction=(0.0, 1.0, 0.0),
        approach_distance_m=0.2,
        source_clearance_offset_m=(0.0, 0.0, 0.2),
        delivery_clearance_offset_m=(0.0, 0.0, 0.2),
        grasp_entry_offset_m=(0.0, 0.0, 0.02),
        post_grasp_offset_m=(0.0, 0.0, 0.04),
        grasp_orientation_wxyz=(0.0, 1.0, 0.0, 0.0),
        limits=MotionLimits(0.01, 0.05, 0.01, 0.05, 2, 3, 1),
    )

    with pytest.raises(WaypointConvergenceError, match="orient_at_staging"):
        for _ in range(7):
            controller.forward()


@pytest.mark.parametrize(
    ("first", "second", "grasp_active", "expected"),
    [
        ("/World/LodgeFranka/panda_leftfinger", "/World/Payload/Mesh", True, "payload_grasp"),
        (
            "/World/LodgeFranka/panda_leftfinger",
            "/World/Payload/Mesh",
            False,
            "premature_payload_contact",
        ),
        ("/World/LodgeFranka/panda_link3", "/World/Wall", True, "forbidden_environment_contact"),
        (
            "/World/LodgeFranka/panda_link0",
            "/World/ground_plane/CollisionPlane",
            False,
            "base_support",
        ),
        ("/World/Payload", "/World/Destination", True, None),
    ],
)
def test_classifies_robot_contacts(
    first: str, second: str, grasp_active: bool, expected: str | None
) -> None:
    assert (
        classify_robot_contact(
            first,
            second,
            payload_root_path="/World/Payload",
            grasp_active=grasp_active,
        )
        == expected
    )


def test_contact_diagnostics_preserve_counts_and_unique_collider_pairs() -> None:
    contacts = [
        {"classification": "forbidden", "first": "/Robot/link", "second": "/Fridge"},
        {"classification": "forbidden", "first": "/Robot/link", "second": "/Fridge"},
        {"classification": "payload", "first": "/Robot/finger", "second": "/Cup"},
    ]

    assert contact_diagnostics(contacts) == {
        "counts": {"forbidden": 2, "payload": 1},
        "phase_counts": {"unknown:forbidden": 2, "unknown:payload": 1},
        "pairs": [
            {"classification": "forbidden", "first": "/Robot/link", "second": "/Fridge"},
            {"classification": "payload", "first": "/Robot/finger", "second": "/Cup"},
        ],
    }
    assert contact_diagnostics(contacts[:1], include_samples=True)["samples"] == contacts[:1]


def test_environment_report_preserves_safe_proximity() -> None:
    assert (
        classify_environment_report(
            [{"separation_m": 0.025, "impulse": [0.0, 0.0, 0.0]}],
            minimum_clearance_m=0.02,
        )
        == "environment_proximity"
    )


@pytest.mark.parametrize(
    "points",
    [
        [],
        [{"separation_m": 0.019, "impulse": [0.0, 0.0, 0.0]}],
        [{"separation_m": 0.025, "impulse": [0.0, 0.0, 0.001]}],
        [{"separation_m": float("nan"), "impulse": [0.0, 0.0, 0.0]}],
    ],
)
def test_environment_report_fails_closed_for_contact_or_invalid_evidence(points) -> None:
    assert (
        classify_environment_report(points, minimum_clearance_m=0.02)
        == "forbidden_environment_contact"
    )


def test_payload_report_requires_physical_contact() -> None:
    proximity = [{"separation_m": 0.005, "impulse": [0.0, 0.0, 0.0]}]
    contact = [{"separation_m": 0.001, "impulse": [0.0, 0.0, 0.01]}]

    assert classify_payload_report(proximity, grasp_active=True) == "payload_proximity"
    assert classify_payload_report(contact, grasp_active=True) == "payload_grasp"
    assert classify_payload_report(contact, grasp_active=False) == "premature_payload_contact"
    assert (
        classify_payload_report([], grasp_active=False, payload_proximity_allowed=True)
        == "payload_proximity"
    )
    assert (
        classify_payload_report(
            contact,
            grasp_active=False,
            payload_proximity_allowed=True,
        )
        == "premature_payload_contact"
    )
    assert classify_payload_report([], grasp_active=True) == "payload_unresolved_contact"


def test_rejects_combined_planning_clearance_over_bound() -> None:
    payload = request()
    payload["parameters"] = {
        "minimum_environment_clearance_m": 0.06,
        "collision_model_uncertainty_m": 0.05,
    }

    with pytest.raises(ValueError, match="cannot exceed"):
        parse_franka_bound_transfer(payload)


def test_grasp_retention_uses_relative_end_effector_payload_motion() -> None:
    grasp_offset = relative_position([1.0, 2.0, 3.0], [0.9, 1.8, 2.7])

    assert retention_error_m(grasp_offset, [1.4, 2.2, 3.1], [1.3, 2.0, 2.8]) == pytest.approx(0.0)
    assert retention_error_m(grasp_offset, [1.4, 2.2, 3.1], [1.1, 2.0, 2.8]) == pytest.approx(0.2)
    assert retention_diagnostics(
        grasp_offset,
        ([1.4, 2.2, 3.1], [1.0, 0.0, 0.0, 0.0]),
        [1.1, 2.0, 2.8],
        tolerance_m=0.1,
    ) == {
        "reference_offset_m": grasp_offset,
        "current_offset_m": pytest.approx([0.3, 0.2, 0.3]),
        "offset_delta_m": pytest.approx([0.2, 0.0, 0.0]),
        "error_m": pytest.approx(0.2),
        "tolerance_m": 0.1,
        "solver_epsilon_m": 0.0001,
        "exceeds_tolerance": True,
    }


def test_grasp_retention_allows_only_submillimeter_solver_noise() -> None:
    assert retention_exceeds_tolerance(0.030057, 0.03) is False
    assert retention_exceeds_tolerance(0.030101, 0.03) is True


def test_grasp_retention_offset_is_invariant_under_tool_rotation() -> None:
    half_sqrt_two = math.sqrt(0.5)

    assert retained_offset_in_tool_frame(
        ([0.0, 0.0, 0.0], [half_sqrt_two, 0.0, 0.0, half_sqrt_two]),
        [0.0, -1.0, 0.0],
    ) == pytest.approx([1.0, 0.0, 0.0])
