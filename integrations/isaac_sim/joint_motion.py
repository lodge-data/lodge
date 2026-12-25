"""Shared tensor conversion and safety gates for learned joint motion."""

from __future__ import annotations

import math
from typing import Any, Sequence

try:
    from .motion_policy_executor import (
        MotionPolicyContractError,
        SafetyDecision,
    )
except ImportError:
    from motion_policy_executor import MotionPolicyContractError, SafetyDecision


class JointPositionSafetyGate:
    """Reject unsafe measured state or learned targets before actuation."""

    def __init__(
        self,
        *,
        joint_names: Sequence[str],
        lower_limits: Sequence[float],
        upper_limits: Sequence[float],
        maximum_velocities: Sequence[float],
        measured_position_tolerances: Sequence[float],
        maximum_target_limit_overshoots: Sequence[float],
        measured_velocity_tolerances: Sequence[float] | None = None,
        measured_velocity_tolerance_fraction: float = 0.0,
    ) -> None:
        self._joint_names = tuple(joint_names)
        self._lower = finite_vector(
            lower_limits,
            length=len(self._joint_names),
            label="joint lower limits",
        )
        self._upper = finite_vector(
            upper_limits,
            length=len(self._joint_names),
            label="joint upper limits",
        )
        self._maximum_velocities = finite_vector(
            maximum_velocities,
            length=len(self._joint_names),
            label="maximum joint velocities",
        )
        if not self._joint_names or len(set(self._joint_names)) != len(self._joint_names):
            raise MotionPolicyContractError("safety gate requires unique joint names")
        if any(lower >= upper for lower, upper in zip(self._lower, self._upper, strict=True)):
            raise MotionPolicyContractError("joint lower limits must be below upper limits")
        if any(maximum <= 0 for maximum in self._maximum_velocities):
            raise MotionPolicyContractError("maximum joint velocities must be positive")
        self._measured_position_tolerances = _non_negative_vector(
            measured_position_tolerances,
            length=len(self._joint_names),
            label="measured position tolerances",
        )
        self._maximum_target_overshoots = _non_negative_vector(
            maximum_target_limit_overshoots,
            length=len(self._joint_names),
            label="maximum target limit overshoots",
        )
        self._measured_velocity_tolerances = _non_negative_vector(
            (
                measured_velocity_tolerances
                if measured_velocity_tolerances is not None
                else [1e-5] * len(self._joint_names)
            ),
            length=len(self._joint_names),
            label="measured velocity tolerances",
        )
        if (
            not math.isfinite(measured_velocity_tolerance_fraction)
            or not 0 <= measured_velocity_tolerance_fraction <= 0.25
        ):
            raise MotionPolicyContractError(
                "measured velocity tolerance fraction must be between zero and 0.25"
            )
        self._measured_velocity_tolerance_fraction = measured_velocity_tolerance_fraction

    def evaluate(
        self,
        observation: dict[str, Any],
        action: dict[str, Any],
    ) -> SafetyDecision:
        measured = observation["robot"]
        names = tuple(action["joint_names"])
        measured_names = tuple(measured["joint_names"])
        current = tuple(float(value) for value in measured["joint_positions"])
        velocities = tuple(float(value) for value in measured["joint_velocities"])
        targets = tuple(float(value) for value in action["joint_position_targets"])
        reason = self._rejection_reason(
            action_names=names,
            measured_names=measured_names,
            positions=current,
            velocities=velocities,
            targets=targets,
        )
        accepted = reason is None
        return SafetyDecision(
            accepted=accepted,
            reason=("learned joint targets are within configured limits" if accepted else reason),
            checks=(
                "joint_identity",
                "measured_joint_position_limits",
                "measured_joint_velocity_limits",
                "target_joint_position_limits",
            ),
        )

    def _rejection_reason(
        self,
        *,
        action_names: tuple[str, ...],
        measured_names: tuple[str, ...],
        positions: tuple[float, ...],
        velocities: tuple[float, ...],
        targets: tuple[float, ...],
    ) -> str | None:
        if action_names != self._joint_names or measured_names != self._joint_names:
            return "robot joint identity changed before actuation"
        for index, name in enumerate(self._joint_names):
            lower = self._lower[index]
            upper = self._upper[index]
            position = positions[index]
            target = targets[index]
            velocity = velocities[index]
            tolerated_lower = lower - self._measured_position_tolerances[index]
            tolerated_upper = upper + self._measured_position_tolerances[index]
            if not tolerated_lower <= position <= tolerated_upper:
                return (
                    f"measured {name} position {position} is outside tolerated bounds "
                    f"[{tolerated_lower}, {tolerated_upper}]"
                )
            if abs(velocity) > (
                self._maximum_velocities[index]
                + self._measured_velocity_tolerances[index]
                + self._maximum_velocities[index] * self._measured_velocity_tolerance_fraction
            ):
                return (
                    f"measured {name} speed {abs(velocity)} exceeds "
                    f"{self._maximum_velocities[index]}"
                )
            target_lower = lower - self._maximum_target_overshoots[index]
            target_upper = upper + self._maximum_target_overshoots[index]
            if not target_lower <= target <= target_upper:
                return (
                    f"commanded {name} target {target} is outside governed bounds "
                    f"[{target_lower}, {target_upper}]"
                )
        return None


def tensor_values(value: Any) -> list[float]:
    array = value.detach().cpu().contiguous().view(-1) if hasattr(value, "detach") else value
    if hasattr(array, "numpy"):
        array = array.numpy()
    if hasattr(array, "tolist"):
        array = array.tolist()
    if isinstance(array, list) and len(array) == 1 and isinstance(array[0], list):
        array = array[0]
    if not isinstance(array, list):
        raise MotionPolicyContractError("policy tensor could not be converted to values")
    if any(isinstance(component, (list, tuple)) for component in array):
        raise MotionPolicyContractError("policy tensor must be flat or contain one row")
    return list(finite_vector(array, length=len(array), label="policy tensor"))


def tensor_bytes(value: Any) -> bytes:
    tensor = value.detach().cpu().contiguous().view(-1)
    return bytes(memoryview(tensor.numpy()).cast("B"))


def first_row(value: Any, *, label: str) -> list[float]:
    array = value.numpy() if hasattr(value, "numpy") else value
    if hasattr(array, "tolist"):
        array = array.tolist()
    if not isinstance(array, list) or len(array) != 1 or not isinstance(array[0], list):
        raise MotionPolicyContractError(f"{label} must contain one row")
    return list(finite_vector(array[0], length=len(array[0]), label=label))


def finite_vector(value: Any, *, length: int, label: str) -> tuple[float, ...]:
    if not isinstance(value, (list, tuple)) or len(value) != length:
        raise MotionPolicyContractError(f"{label} must contain {length} values")
    result = tuple(float(component) for component in value)
    if not all(math.isfinite(component) for component in result):
        raise MotionPolicyContractError(f"{label} must be finite")
    return result


def _non_negative_vector(value: Any, *, length: int, label: str) -> tuple[float, ...]:
    result = finite_vector(value, length=length, label=label)
    if any(component < 0 for component in result):
        raise MotionPolicyContractError(f"{label} must be non-negative")
    return result


__all__ = [
    "JointPositionSafetyGate",
    "finite_vector",
    "first_row",
    "tensor_bytes",
    "tensor_values",
]
