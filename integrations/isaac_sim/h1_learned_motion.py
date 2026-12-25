"""Isaac H1 adapters for governed learned joint-motion execution."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any, Sequence

try:
    from .joint_motion import (
        JointPositionSafetyGate,
    )
    from .joint_motion import (
        finite_vector as _finite_vector,
    )
    from .joint_motion import (
        first_row as _first_row,
    )
    from .joint_motion import (
        tensor_bytes as _tensor_bytes,
    )
    from .joint_motion import (
        tensor_values as _tensor_values,
    )
    from .motion_policy_executor import (
        ACTION_VERSION,
        MotionPolicyContractError,
        PolicyInference,
    )
except ImportError:
    from joint_motion import (
        JointPositionSafetyGate,
    )
    from joint_motion import (
        finite_vector as _finite_vector,
    )
    from joint_motion import (
        first_row as _first_row,
    )
    from joint_motion import (
        tensor_bytes as _tensor_bytes,
    )
    from joint_motion import (
        tensor_values as _tensor_values,
    )
    from motion_policy_executor import (
        ACTION_VERSION,
        MotionPolicyContractError,
        PolicyInference,
    )


@dataclass(frozen=True)
class PlanarGoalLimits:
    position_tolerance_m: float
    linear_gain_per_second: float
    angular_gain_per_second: float
    maximum_forward_velocity_mps: float
    maximum_lateral_velocity_mps: float
    maximum_yaw_velocity_rps: float

    def __post_init__(self) -> None:
        values = (
            self.position_tolerance_m,
            self.linear_gain_per_second,
            self.angular_gain_per_second,
            self.maximum_forward_velocity_mps,
            self.maximum_lateral_velocity_mps,
            self.maximum_yaw_velocity_rps,
        )
        if not all(math.isfinite(value) and value > 0 for value in values):
            raise MotionPolicyContractError("planar goal limits must be finite and positive")


def planar_goal_command(
    *,
    current_position_m: Sequence[float],
    current_orientation_wxyz: Sequence[float],
    goal_position_m: Sequence[float],
    goal_orientation_wxyz: Sequence[float],
    limits: PlanarGoalLimits,
) -> tuple[float, float, float]:
    current = _finite_vector(current_position_m, length=3, label="current position")
    goal = _finite_vector(goal_position_m, length=3, label="goal position")
    current_yaw = _quaternion_yaw(current_orientation_wxyz)
    goal_yaw = _quaternion_yaw(goal_orientation_wxyz)
    dx = goal[0] - current[0]
    dy = goal[1] - current[1]
    distance = math.hypot(dx, dy)
    if distance <= limits.position_tolerance_m:
        return (
            0.0,
            0.0,
            _clamp(
                _wrap_angle(goal_yaw - current_yaw) * limits.angular_gain_per_second,
                limits.maximum_yaw_velocity_rps,
            ),
        )
    cosine = math.cos(current_yaw)
    sine = math.sin(current_yaw)
    local_forward = cosine * dx + sine * dy
    local_lateral = -sine * dx + cosine * dy
    travel_yaw = math.atan2(dy, dx)
    return (
        _clamp(
            local_forward * limits.linear_gain_per_second,
            limits.maximum_forward_velocity_mps,
        ),
        _clamp(
            local_lateral * limits.linear_gain_per_second,
            limits.maximum_lateral_velocity_mps,
        ),
        _clamp(
            _wrap_angle(travel_yaw - current_yaw) * limits.angular_gain_per_second,
            limits.maximum_yaw_velocity_rps,
        ),
    )


class H1PolicyAdapter:
    """Expose NVIDIA's H1 locomotion network without allowing direct actuation."""

    def __init__(
        self,
        controller: Any,
        *,
        torch: Any,
        limits: PlanarGoalLimits,
    ) -> None:
        self._controller = controller
        self._torch = torch
        self._limits = limits

    def infer(
        self, observation: dict[str, Any], *, recurrent_state: bytes | None
    ) -> PolicyInference:
        if recurrent_state is not None:
            raise MotionPolicyContractError(
                "H1 flat-terrain policy does not accept recurrent state"
            )
        positions, orientations = self._controller.robot.get_world_poses()
        current_position = _first_row(positions, label="H1 base position")
        current_orientation = _first_row(orientations, label="H1 base orientation")
        goal = observation["goal"]
        command_values = planar_goal_command(
            current_position_m=current_position,
            current_orientation_wxyz=current_orientation,
            goal_position_m=goal["position_m"],
            goal_orientation_wxyz=goal["orientation_wxyz"],
            limits=self._limits,
        )
        device = self._torch.device(str(self._controller.robot._device))
        command = self._torch.tensor(command_values, dtype=self._torch.float32, device=device)
        model_input = self._controller._compute_observation(command)
        model_output = self._controller._compute_action(model_input)
        self._controller._previous_action = model_output.clone()
        targets = self._controller.default_pos + (model_output * self._controller._action_scale)
        action = {
            "contract_version": ACTION_VERSION,
            "sequence": observation["sequence"],
            "kind": "joint_position_targets",
            "joint_names": list(self._controller.robot.dof_names),
            "joint_position_targets": _tensor_values(targets),
            "recurrent_state_sha256": None,
        }
        return PolicyInference(
            action_json=json.dumps(
                action,
                sort_keys=True,
                separators=(",", ":"),
                allow_nan=False,
            ).encode("utf-8"),
            model_input=_tensor_bytes(model_input),
            model_output=_tensor_bytes(model_output),
        )


class H1JointRobotAdapter:
    """Read and apply named H1 joint positions through Isaac tensor bridges."""

    def __init__(self, controller: Any, *, torch: Any, warp: Any) -> None:
        self._controller = controller
        self._torch = torch
        self._warp = warp

    def read_joint_state(self) -> tuple[list[str], list[float], list[float]]:
        robot = self._controller.robot
        return (
            list(robot.dof_names),
            _tensor_values(robot.get_dof_positions()),
            _tensor_values(robot.get_dof_velocities()),
        )

    def apply_joint_position_targets(
        self,
        *,
        joint_names: Sequence[str],
        positions: Sequence[float],
    ) -> None:
        expected = tuple(self._controller.robot.dof_names)
        if tuple(joint_names) != expected:
            raise MotionPolicyContractError("H1 target joint order changed before actuation")
        device = self._torch.device(str(self._controller.robot._device))
        targets = self._torch.tensor(positions, dtype=self._torch.float32, device=device)
        self._controller.robot.set_dof_position_targets(positions=self._warp.from_torch(targets))


def _quaternion_yaw(value: Sequence[float]) -> float:
    w, x, y, z = _finite_vector(value, length=4, label="orientation")
    norm = math.sqrt(w * w + x * x + y * y + z * z)
    if norm < 1e-9:
        raise MotionPolicyContractError("orientation cannot be zero")
    w, x, y, z = (component / norm for component in (w, x, y, z))
    return math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))


def _wrap_angle(value: float) -> float:
    return math.atan2(math.sin(value), math.cos(value))


def _clamp(value: float, maximum: float) -> float:
    return max(-maximum, min(maximum, value))


__all__ = [
    "H1JointRobotAdapter",
    "H1PolicyAdapter",
    "JointPositionSafetyGate",
    "PlanarGoalLimits",
    "planar_goal_command",
]
