from __future__ import annotations

import json

import pytest

from integrations.isaac_sim.franka_learned_motion import (
    FrankaDrawerPolicyAdapter,
    FrankaJointRobotAdapter,
)


class _Tensor:
    def __init__(self, values):
        self.values = list(values)

    def __getitem__(self, item):
        return _Tensor(self.values[item])

    def detach(self):
        return self

    def cpu(self):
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


class _Warp:
    @staticmethod
    def from_torch(value):
        return tuple(value.values)


class _Robot:
    dof_names = [f"joint_{index}" for index in range(9)]
    _device = "cuda:0"

    def __init__(self):
        self.targets = []

    def get_dof_positions(self, *, dof_indices):
        assert dof_indices == "policy-indices"
        return _Tensor([index / 10 for index in range(8)])

    def get_dof_velocities(self, *, dof_indices):
        assert dof_indices == "policy-indices"
        return _Tensor([index / 100 for index in range(8)])

    def set_dof_position_targets(self, *, positions, dof_indices):
        self.targets.append((positions, dof_indices))


class _Controller:
    def __init__(self):
        self.robot = _Robot()
        self.default_pos = _Tensor([0.0] * 9)
        self._action_scale = 0.5
        self._previous_action = None
        self._indices = "policy-indices"

    def _compute_observation(self):
        return _Tensor([float(index) for index in range(31)])

    def _compute_action(self, _observation):
        return _Tensor([0.2, -0.2, 0.1, -0.1, 0.05, -0.05, 0.3, -0.3])


def test_franka_policy_adapter_preserves_native_network_action_mapping() -> None:
    controller = _Controller()
    adapter = FrankaDrawerPolicyAdapter(
        controller,
        lower_limits=[-0.08] * 7 + [0.0],
        upper_limits=[0.08] * 7 + [0.04],
    )

    inference = adapter.infer(
        {"sequence": 4, "robot": {"joint_positions": [0.0] * 8}},
        recurrent_state=None,
    )

    action = json.loads(inference.action_json)
    assert action["sequence"] == 4
    assert action["joint_names"] == [f"joint_{index}" for index in range(8)]
    assert action["joint_position_targets"] == pytest.approx(
        [0.1, -0.1, 0.05, -0.05, 0.025, -0.025, 0.15, -0.15]
    )
    assert inference.model_input is not None and len(inference.model_input) == 31 * 4
    assert inference.model_output is not None and len(inference.model_output) == 8 * 4
    assert controller._previous_action.values == pytest.approx(
        [0.2, -0.2, 0.1, -0.1, 0.05, -0.05, 0.3, -0.3]
    )
    assert adapter.target_limit_overshoot_count == 4
    assert adapter.maximum_arm_target_overshoot_radians == pytest.approx(0.07)
    assert adapter.maximum_gripper_target_overshoot_m == pytest.approx(0.15)
    assert adapter.action_mapping_payload()["controlled_dof_indices"] == list(range(8))
    assert adapter.action_mapping_payload()["mimic_dof_index"] == 8


def test_franka_policy_adapter_rejects_recurrent_state() -> None:
    with pytest.raises(ValueError, match="does not accept recurrent state"):
        FrankaDrawerPolicyAdapter(
            _Controller(),
            lower_limits=[-1.0] * 8,
            upper_limits=[1.0] * 8,
        ).infer(
            {"sequence": 0, "robot": {"joint_positions": [0.0] * 9}},
            recurrent_state=b"unexpected",
        )


def test_franka_joint_adapter_reads_and_commands_policy_joints_only() -> None:
    controller = _Controller()
    adapter = FrankaJointRobotAdapter(controller, torch=_Torch, warp=_Warp)

    names, positions, velocities = adapter.read_joint_state()
    adapter.apply_joint_position_targets(joint_names=names, positions=[0.0] * 8)

    assert names == [f"joint_{index}" for index in range(8)]
    assert positions == pytest.approx([index / 10 for index in range(8)])
    assert velocities == pytest.approx([index / 100 for index in range(8)])
    assert controller.robot.targets == [((0.0,) * 8, "policy-indices")]
    with pytest.raises(ValueError, match="joint order"):
        adapter.apply_joint_position_targets(joint_names=list(reversed(names)), positions=[0.0] * 8)
