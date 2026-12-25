from __future__ import annotations

import json
import math

import pytest

from integrations.isaac_sim.h1_learned_motion import (
    H1JointRobotAdapter,
    H1PolicyAdapter,
    JointPositionSafetyGate,
    PlanarGoalLimits,
    planar_goal_command,
)
from integrations.isaac_sim.validate_h1_learned_motion import (
    _joint_limits,
    _joint_maximum_velocities,
)


class _Array:
    def __init__(self, values):
        self._values = values

    def numpy(self):
        return self

    def tolist(self):
        return self._values


class _Tensor:
    def __init__(self, values):
        self.values = list(values)

    def detach(self):
        return self

    def cpu(self):
        return self

    def to(self, **_kwargs):
        return self

    def contiguous(self):
        return self

    def view(self, _shape):
        return self

    def numpy(self):
        import array

        return array.array("f", self.values)

    def clone(self):
        return _Tensor(self.values)

    def __mul__(self, value):
        return _Tensor([item * value for item in self.values])

    def __add__(self, other):
        return _Tensor(
            [left + right for left, right in zip(self.values, other.values, strict=True)]
        )


class _Torch:
    float32 = "float32"

    @staticmethod
    def device(value):
        return value

    @staticmethod
    def tensor(values, **_kwargs):
        return _Tensor(values)


class _Robot:
    dof_names = ["hip", "knee"]
    _device = "cpu"

    def __init__(self):
        self.targets = []

    def get_world_poses(self):
        return _Array([[0.0, 0.0, 1.05]]), _Array([[1.0, 0.0, 0.0, 0.0]])

    def get_dof_positions(self):
        return _Tensor([0.1, -0.1])

    def get_dof_velocities(self):
        return _Tensor([0.0, 0.0])

    def get_dof_limits(self):
        return _Array([[-1.0, -2.0]]), _Array([[1.0, 2.0]])

    def get_dof_max_velocities(self):
        return _Array([[4.0, 5.0]])

    def set_dof_position_targets(self, *, positions):
        self.targets.append(positions)


class _RowRobot(_Robot):
    def get_dof_positions(self):
        return _Array([[0.1, -0.1]])

    def get_dof_velocities(self):
        return _Array([[0.0, 0.0]])


class _Controller:
    def __init__(self):
        self.robot = _Robot()
        self.default_pos = _Tensor([0.0, 0.0])
        self._action_scale = 0.5
        self._previous_action = None
        self.commands = []

    def _compute_observation(self, command):
        self.commands.append(command.values)
        return _Tensor([*command.values, 0.1, -0.1])

    def _compute_action(self, _observation):
        return _Tensor([0.2, -0.2])


class _Warp:
    @staticmethod
    def from_torch(value):
        return tuple(value.values)


def _limits() -> PlanarGoalLimits:
    return PlanarGoalLimits(
        position_tolerance_m=0.1,
        linear_gain_per_second=1.0,
        angular_gain_per_second=2.0,
        maximum_forward_velocity_mps=0.8,
        maximum_lateral_velocity_mps=0.4,
        maximum_yaw_velocity_rps=1.0,
    )


def test_planar_goal_command_rotates_world_error_into_robot_frame() -> None:
    half_turn_z = math.sin(math.pi / 4)
    half_turn_w = math.cos(math.pi / 4)

    command = planar_goal_command(
        current_position_m=[0.0, 0.0, 0.0],
        current_orientation_wxyz=[half_turn_w, 0.0, 0.0, half_turn_z],
        goal_position_m=[0.0, 1.0, 0.0],
        goal_orientation_wxyz=[1.0, 0.0, 0.0, 0.0],
        limits=_limits(),
    )

    assert command == pytest.approx((0.8, 0.0, 0.0), abs=1e-7)


def test_planar_goal_command_turns_to_goal_orientation_after_arrival() -> None:
    command = planar_goal_command(
        current_position_m=[0.0, 0.0, 0.0],
        current_orientation_wxyz=[1.0, 0.0, 0.0, 0.0],
        goal_position_m=[0.05, 0.0, 0.0],
        goal_orientation_wxyz=[math.cos(math.pi / 4), 0.0, 0.0, math.sin(math.pi / 4)],
        limits=_limits(),
    )

    assert command == pytest.approx((0.0, 0.0, 1.0))


def test_h1_policy_adapter_preserves_raw_tensors_and_returns_named_targets() -> None:
    controller = _Controller()
    adapter = H1PolicyAdapter(
        controller,
        torch=_Torch,
        limits=_limits(),
    )

    inference = adapter.infer(
        {
            "sequence": 7,
            "goal": {
                "position_m": [1.0, 0.0, 0.0],
                "orientation_wxyz": [1.0, 0.0, 0.0, 0.0],
            },
        },
        recurrent_state=None,
    )

    action = json.loads(inference.action_json)
    assert controller.commands == [[0.8, 0.0, 0.0]]
    assert action["sequence"] == 7
    assert action["joint_names"] == ["hip", "knee"]
    assert action["joint_position_targets"] == pytest.approx([0.1, -0.1])
    assert inference.model_input is not None and len(inference.model_input) == 20
    assert inference.model_output is not None and len(inference.model_output) == 8
    assert controller._previous_action.values == [0.2, -0.2]


def test_h1_joint_adapter_applies_only_exact_joint_order() -> None:
    controller = _Controller()
    adapter = H1JointRobotAdapter(controller, torch=_Torch, warp=_Warp)

    names, positions, velocities = adapter.read_joint_state()
    assert names == ["hip", "knee"]
    assert positions == pytest.approx([0.1, -0.1])
    assert velocities == pytest.approx([0.0, 0.0])
    adapter.apply_joint_position_targets(
        joint_names=["hip", "knee"],
        positions=[0.2, -0.2],
    )

    assert controller.robot.targets == [(0.2, -0.2)]
    with pytest.raises(ValueError, match="joint order"):
        adapter.apply_joint_position_targets(
            joint_names=["knee", "hip"],
            positions=[-0.2, 0.2],
        )


def test_h1_joint_adapter_reads_single_articulation_row() -> None:
    controller = _Controller()
    controller.robot = _RowRobot()
    adapter = H1JointRobotAdapter(controller, torch=_Torch, warp=_Warp)

    names, positions, velocities = adapter.read_joint_state()

    assert names == ["hip", "knee"]
    assert positions == pytest.approx([0.1, -0.1])
    assert velocities == pytest.approx([0.0, 0.0])


def test_h1_joint_limits_use_experimental_articulation_api() -> None:
    lower, upper = _joint_limits(_Robot())

    assert lower == [-1.0, -2.0]
    assert upper == [1.0, 2.0]
    assert _joint_maximum_velocities(_Robot()) == [4.0, 5.0]


def test_joint_safety_gate_rejects_target_and_measured_velocity_violations() -> None:
    gate = JointPositionSafetyGate(
        joint_names=["hip", "knee"],
        lower_limits=[-1.0, -1.0],
        upper_limits=[1.0, 1.0],
        maximum_velocities=[2.0, 2.0],
        measured_position_tolerances=[0.01, 0.01],
        maximum_target_limit_overshoots=[0.2, 0.2],
    )
    observation = {
        "robot": {
            "joint_names": ["hip", "knee"],
            "joint_positions": [0.0, 0.0],
            "joint_velocities": [0.0, 0.0],
        }
    }

    accepted = gate.evaluate(
        observation,
        {"joint_names": ["hip", "knee"], "joint_position_targets": [0.1, -0.1]},
    )
    rejected = gate.evaluate(
        observation,
        {"joint_names": ["hip", "knee"], "joint_position_targets": [1.3, -0.1]},
    )
    fast_observation = {
        "robot": {
            **observation["robot"],
            "joint_velocities": [2.1, 0.0],
        }
    }
    rejected_velocity = gate.evaluate(
        fast_observation,
        {"joint_names": ["hip", "knee"], "joint_position_targets": [0.1, -0.1]},
    )
    tolerated_position = gate.evaluate(
        {
            "robot": {
                **observation["robot"],
                "joint_positions": [-1.005, 0.0],
            }
        },
        {"joint_names": ["hip", "knee"], "joint_position_targets": [-1.0, -0.1]},
    )
    tolerated_target = gate.evaluate(
        observation,
        {"joint_names": ["hip", "knee"], "joint_position_targets": [1.1, -0.1]},
    )
    rounding_tolerated_velocity = gate.evaluate(
        {
            "robot": {
                **observation["robot"],
                "joint_velocities": [2.000001, 0.0],
            }
        },
        {"joint_names": ["hip", "knee"], "joint_position_targets": [0.1, -0.1]},
    )

    assert accepted.accepted is True
    assert rejected.accepted is False
    assert rejected_velocity.accepted is False
    assert tolerated_position.accepted is True
    assert tolerated_target.accepted is True
    assert rounding_tolerated_velocity.accepted is True
    assert "commanded hip target" in rejected.reason
    assert "measured hip speed" in rejected_velocity.reason
