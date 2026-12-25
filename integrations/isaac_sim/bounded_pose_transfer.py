"""Convergence-gated Cartesian transfer control for articulated manipulators."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

try:
    from .pose_transfer_phases import TransferPhase, build_transfer_phases, phase_index
except ImportError:
    from pose_transfer_phases import TransferPhase, build_transfer_phases, phase_index


class WaypointConvergenceError(RuntimeError):
    """Raised when a manipulator cannot stably reach a required pose."""


@dataclass(frozen=True)
class MotionLimits:
    position_step_m: float
    orientation_step_radians: float
    position_tolerance_m: float
    orientation_tolerance_radians: float
    stable_frames: int
    waypoint_timeout_frames: int
    gripper_dwell_frames: int


def quaternion_distance_radians(first: Any, second: Any) -> float:
    """Return the shortest angular distance between normalized WXYZ quaternions."""
    dot = abs(float(first @ second))
    return 2.0 * math.acos(min(1.0, max(-1.0, dot)))


def _bounded_vector_step(current: Any, target: Any, maximum_step: float, np_module: Any) -> Any:
    delta = target - current
    distance = float(np_module.linalg.norm(delta))
    if distance <= maximum_step or distance == 0.0:
        return target.copy()
    return current + delta * (maximum_step / distance)


def _bounded_quaternion_step(
    current: Any,
    target: Any,
    maximum_step_radians: float,
    np_module: Any,
) -> Any:
    current = current / np_module.linalg.norm(current)
    target = target / np_module.linalg.norm(target)
    if float(current @ target) < 0.0:
        target = -target
    distance = quaternion_distance_radians(current, target)
    if distance <= maximum_step_radians or distance == 0.0:
        return target.copy()
    fraction = maximum_step_radians / distance
    interpolated = current * (1.0 - fraction) + target * fraction
    return interpolated / np_module.linalg.norm(interpolated)


class BoundedPoseTransfer:
    """Execute a configured transfer only after every required pose converges."""

    def __init__(
        self,
        *,
        robot: Any,
        np_module: Any,
        pickup_position: list[float],
        delivery_position: list[float],
        retreat_staging_position: list[float],
        orientation_staging_position: list[float],
        approach_direction: tuple[float, float, float],
        approach_distance_m: float,
        source_clearance_offset_m: tuple[float, float, float],
        delivery_clearance_offset_m: tuple[float, float, float],
        grasp_entry_offset_m: tuple[float, float, float],
        post_grasp_offset_m: tuple[float, float, float],
        grasp_orientation_wxyz: tuple[float, float, float, float],
        limits: MotionLimits,
    ) -> None:
        self.robot = robot
        self._np = np_module
        self._pickup = np_module.asarray(pickup_position, dtype=float)
        self._delivery = np_module.asarray(delivery_position, dtype=float)
        self._retreat_staging = np_module.asarray(retreat_staging_position, dtype=float)
        self._orientation_staging = np_module.asarray(orientation_staging_position, dtype=float)
        self._approach = np_module.asarray(approach_direction, dtype=float) * approach_distance_m
        self._source_clearance = np_module.asarray(source_clearance_offset_m, dtype=float)
        self._delivery_clearance = np_module.asarray(delivery_clearance_offset_m, dtype=float)
        self._grasp_entry = np_module.asarray(grasp_entry_offset_m, dtype=float)
        self._post_grasp = np_module.asarray(post_grasp_offset_m, dtype=float)
        self._orientation = np_module.asarray(grasp_orientation_wxyz, dtype=float)
        self._limits = limits
        self._phase_index = 0
        self._phase_frame = 0
        self._stable_frames = 0
        self._entry_position = None
        self._phases = self._build_phases()

    def _build_phases(self) -> list[TransferPhase]:
        return build_transfer_phases(
            pickup=self._pickup,
            delivery=self._delivery,
            retreat_staging=self._retreat_staging,
            orientation_staging=self._orientation_staging,
            approach=self._approach,
            source_clearance=self._source_clearance,
            delivery_clearance=self._delivery_clearance,
            grasp_entry=self._grasp_entry,
            post_grasp=self._post_grasp,
        )

    @property
    def phase_index(self) -> int:
        return self._phase_index

    @property
    def phase_name(self) -> str:
        return "complete" if self.is_done() else self._phases[self._phase_index].name

    @property
    def grasp_active(self) -> bool:
        return self.close_phase_index <= self._phase_index <= phase_index(
            self._phases, "open_gripper"
        )

    @property
    def close_phase_index(self) -> int:
        return phase_index(self._phases, "close_gripper")

    @property
    def delivery_phase_index(self) -> int:
        return phase_index(self._phases, "move_to_delivery_clearance")

    def set_delivery_position(self, position: list[float]) -> None:
        if self._phase_index > self.delivery_phase_index:
            raise RuntimeError("delivery target cannot change after transfer begins")
        self._delivery = self._np.asarray(position, dtype=float)
        self._phases = self._build_phases()

    def reset_robot(self) -> None:
        self.robot.reset_to_default_pose()
        self._phase_index = 0
        self._phase_frame = 0
        self._stable_frames = 0
        self._entry_position = None

    def is_done(self) -> bool:
        return self._phase_index >= len(self._phases)

    def current_pose(self) -> tuple[list[float], list[float]]:
        _joints, positions, orientations = self.robot.get_current_state()
        return positions[0].tolist(), orientations[0].tolist()

    def current_target(self) -> list[float] | None:
        if self.is_done() or self._phases[self._phase_index].position is None:
            return None
        target = (
            self._entry_position
            if self._entry_position is not None
            else self._phases[self._phase_index].position
        )
        return target.tolist()

    def forward(self) -> bool:
        if self.is_done():
            return False
        phase = self._phases[self._phase_index]
        self._phase_frame += 1
        if phase.gripper is not None:
            if phase.gripper == "close":
                self.robot.close_gripper()
            else:
                self.robot.open_gripper()
            if self._phase_frame >= self._limits.gripper_dwell_frames:
                self._advance()
            return True

        _joints, positions, orientations = self.robot.get_current_state()
        current_position = positions[0]
        current_orientation = orientations[0]
        if phase.hold_entry_position and self._entry_position is None:
            self._entry_position = current_position.copy()
        target_position = (
            self._entry_position if self._entry_position is not None else phase.position
        )
        position_error = float(self._np.linalg.norm(target_position - current_position))
        orientation_error = (
            quaternion_distance_radians(current_orientation, self._orientation)
            if phase.orientation_required
            else 0.0
        )
        converged = (
            position_error <= self._limits.position_tolerance_m
            and orientation_error <= self._limits.orientation_tolerance_radians
        )
        self._stable_frames = self._stable_frames + 1 if converged else 0
        if self._stable_frames >= self._limits.stable_frames:
            self._advance()
            return True
        if self._phase_frame >= self._limits.waypoint_timeout_frames:
            control_diagnostics = (
                self.robot.control_diagnostics()
                if hasattr(self.robot, "control_diagnostics")
                else None
            )
            raise WaypointConvergenceError(
                f"waypoint {phase.name!r} did not converge in "
                f"{self._limits.waypoint_timeout_frames} frames: "
                f"position_error_m={position_error:.6f}, "
                f"orientation_error_rad={orientation_error:.6f}, "
                f"actual_position={current_position.tolist()}, "
                f"target_position={target_position.tolist()}, "
                f"actual_orientation_wxyz={current_orientation.tolist()}, "
                f"target_orientation_wxyz={self._orientation.tolist()}, "
                f"control_diagnostics={control_diagnostics}"
            )
        command_position = _bounded_vector_step(
            current_position,
            target_position,
            self._limits.position_step_m,
            self._np,
        )
        command_orientation = None
        if phase.orientation_required:
            command_orientation = _bounded_quaternion_step(
                current_orientation,
                self._orientation,
                self._limits.orientation_step_radians,
                self._np,
            )
        self.robot.set_end_effector_pose(
            position=command_position,
            orientation=command_orientation,
        )
        return True

    def _advance(self) -> None:
        self._phase_index += 1
        self._phase_frame = 0
        self._stable_frames = 0
        self._entry_position = None


__all__ = [
    "BoundedPoseTransfer",
    "MotionLimits",
    "WaypointConvergenceError",
    "quaternion_distance_radians",
]
