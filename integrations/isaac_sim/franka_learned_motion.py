"""Isaac Franka adapters for governed learned drawer motion."""

from __future__ import annotations

import json
import math
from typing import Any, Sequence

try:
    from .joint_motion import tensor_bytes, tensor_values
    from .motion_policy_executor import (
        ACTION_VERSION,
        MotionPolicyContractError,
        PolicyInference,
    )
except ImportError:
    from joint_motion import tensor_bytes, tensor_values
    from motion_policy_executor import (
        ACTION_VERSION,
        MotionPolicyContractError,
        PolicyInference,
    )


class FrankaDrawerPolicyAdapter:
    """Expose NVIDIA's trained drawer policy without allowing direct actuation."""

    def __init__(
        self,
        controller: Any,
        *,
        lower_limits: Sequence[float],
        upper_limits: Sequence[float],
    ) -> None:
        self._controller = controller
        self._lower = _limits(lower_limits, label="Franka lower limits")
        self._upper = _limits(upper_limits, label="Franka upper limits")
        if len(self._lower) != 8 or len(self._upper) != 8:
            raise MotionPolicyContractError("Franka policy requires eight controlled joint limits")
        if any(lower >= upper for lower, upper in zip(self._lower, self._upper, strict=True)):
            raise MotionPolicyContractError("Franka lower limits must be below upper limits")
        self.target_limit_overshoot_count = 0
        self.maximum_arm_target_overshoot_radians = 0.0
        self.maximum_gripper_target_overshoot_m = 0.0

    def infer(
        self,
        observation: dict[str, Any],
        *,
        recurrent_state: bytes | None,
    ) -> PolicyInference:
        if recurrent_state is not None:
            raise MotionPolicyContractError("Franka drawer policy does not accept recurrent state")
        model_input = self._controller._compute_observation()
        model_output = self._controller._compute_action(model_input)
        self._controller._previous_action = model_output.clone()
        raw_actions = tensor_values(model_output)
        defaults = tensor_values(self._controller.default_pos)
        if len(raw_actions) != 8 or len(defaults) < 8:
            raise MotionPolicyContractError("Franka policy returned an invalid action shape")
        targets = [
            defaults[index] + raw_actions[index] * self._controller._action_scale
            for index in range(8)
        ]
        overshoots = [
            max(lower - target, target - upper, 0.0)
            for target, lower, upper in zip(targets, self._lower, self._upper, strict=True)
        ]
        self.target_limit_overshoot_count += sum(value > 0 for value in overshoots)
        self.maximum_arm_target_overshoot_radians = max(
            self.maximum_arm_target_overshoot_radians,
            *overshoots[:7],
        )
        self.maximum_gripper_target_overshoot_m = max(
            self.maximum_gripper_target_overshoot_m,
            overshoots[7],
        )
        action = {
            "contract_version": ACTION_VERSION,
            "sequence": observation["sequence"],
            "kind": "joint_position_targets",
            "joint_names": list(self._controller.robot.dof_names[:8]),
            "joint_position_targets": targets,
            "recurrent_state_sha256": None,
        }
        return PolicyInference(
            action_json=json.dumps(
                action,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8"),
            model_input=tensor_bytes(model_input),
            model_output=tensor_bytes(model_output),
        )

    def action_mapping_payload(self) -> dict[str, Any]:
        return {
            "formula": "default_pos[:8] + policy_action * action_scale",
            "controlled_dof_indices": list(range(8)),
            "mimic_dof_index": 8,
            "target_limit_overshoot_count": self.target_limit_overshoot_count,
            "maximum_arm_target_overshoot_radians": self.maximum_arm_target_overshoot_radians,
            "maximum_gripper_target_overshoot_m": self.maximum_gripper_target_overshoot_m,
        }


def _limits(values: Sequence[float], *, label: str) -> tuple[float, ...]:
    result = tuple(float(value) for value in values)
    if not result or not all(math.isfinite(value) for value in result):
        raise MotionPolicyContractError(f"{label} must be finite")
    return result


class FrankaJointRobotAdapter:
    """Read and apply the eight joints controlled by NVIDIA's policy."""

    def __init__(self, controller: Any, *, torch: Any, warp: Any) -> None:
        self._controller = controller
        self._torch = torch
        self._warp = warp

    @property
    def joint_names(self) -> tuple[str, ...]:
        return tuple(self._controller.robot.dof_names[:8])

    def read_joint_state(self) -> tuple[list[str], list[float], list[float]]:
        robot = self._controller.robot
        return (
            list(self.joint_names),
            tensor_values(robot.get_dof_positions(dof_indices=self._controller._indices)),
            tensor_values(robot.get_dof_velocities(dof_indices=self._controller._indices)),
        )

    def apply_joint_position_targets(
        self,
        *,
        joint_names: Sequence[str],
        positions: Sequence[float],
    ) -> None:
        if tuple(joint_names) != self.joint_names:
            raise MotionPolicyContractError("Franka target joint order changed before actuation")
        device = self._torch.device(str(self._controller.robot._device))
        targets = self._torch.tensor(
            positions,
            dtype=self._torch.float32,
            device=device,
        )
        self._controller.robot.set_dof_position_targets(
            positions=self._warp.from_torch(targets),
            dof_indices=self._controller._indices,
        )


__all__ = ["FrankaDrawerPolicyAdapter", "FrankaJointRobotAdapter"]
