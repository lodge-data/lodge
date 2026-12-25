"""Collision-aware execution of the shared semantic pose-transfer plan."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

try:
    from .bounded_pose_transfer import WaypointConvergenceError, quaternion_distance_radians
    from .cumotion_scene_planner import CollisionFreePlanError
    from .pose_transfer_phases import (
        TransferPhase,
        build_transfer_phases,
        phase_index,
    )
except ImportError:
    from bounded_pose_transfer import WaypointConvergenceError, quaternion_distance_radians
    from cumotion_scene_planner import CollisionFreePlanError
    from pose_transfer_phases import TransferPhase, build_transfer_phases, phase_index


@dataclass(frozen=True)
class PlannedMotionLimits:
    physics_dt_seconds: float
    position_tolerance_m: float
    orientation_tolerance_radians: float
    maximum_joint_tracking_error_radians: float
    stable_frames: int
    waypoint_timeout_frames: int
    gripper_dwell_frames: int


class PlannedPoseTransfer:
    """Execute semantic transfer phases through a collision-aware pose planner."""

    def __init__(
        self,
        *,
        robot: Any,
        planner: Any,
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
        grasp_orientation_candidates_wxyz: tuple[tuple[float, float, float, float], ...],
        limits: PlannedMotionLimits,
        insertion_waypoint_count: int = 1,
        delivery_waypoint_count: int = 1,
    ) -> None:
        if limits.physics_dt_seconds <= 0.0:
            raise ValueError("physics timestep must be positive")
        if limits.maximum_joint_tracking_error_radians <= 0.0:
            raise ValueError("maximum joint tracking error must be positive")
        self.robot = robot
        self._planner = planner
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
        if not grasp_orientation_candidates_wxyz:
            raise ValueError("at least one grasp orientation candidate is required")
        self._orientation_candidates = [
            np_module.asarray(candidate, dtype=float)
            for candidate in grasp_orientation_candidates_wxyz
        ]
        self._insertion_waypoint_count = insertion_waypoint_count
        self._delivery_waypoint_count = delivery_waypoint_count
        self._orientation = None
        self._selected_candidate_index = None
        self._candidate_search_index = 0
        self._candidate_trials: list[dict[str, Any]] = []
        self._limits = limits
        self._phase_index = 0
        self._phase_frame = 0
        self._stable_frames = 0
        self._entry_position = None
        self._motion = None
        self._motion_time = 0.0
        self._planning_evidence: list[dict[str, Any]] = []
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
            insertion_waypoint_count=self._insertion_waypoint_count,
            delivery_waypoint_count=self._delivery_waypoint_count,
        )

    @property
    def phase_index(self) -> int:
        return self._phase_index

    @property
    def phase_name(self) -> str:
        return "complete" if self.is_done() else self._phases[self._phase_index].name

    @property
    def grasp_active(self) -> bool:
        return (
            self.close_phase_index <= self._phase_index <= phase_index(self._phases, "open_gripper")
        )

    @property
    def payload_proximity_allowed(self) -> bool:
        return (
            phase_index(self._phases, "align_to_grasp")
            <= self._phase_index
            <= phase_index(self._phases, "open_gripper")
        )

    @property
    def close_phase_index(self) -> int:
        return phase_index(self._phases, "close_gripper")

    @property
    def delivery_phase_index(self) -> int:
        return phase_index(self._phases, "move_to_delivery_clearance")

    @property
    def planning_evidence(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self._planning_evidence]

    @property
    def candidate_trials(self) -> list[dict[str, Any]]:
        return [dict(item) for item in self._candidate_trials]

    def reject_current_candidate(self, *, outcome: str, reason: dict[str, Any]) -> bool:
        if outcome not in {"physics_rejected", "planning_rejected"}:
            raise ValueError("candidate rejection outcome is invalid")
        if self._selected_candidate_index is None or self._phase_index >= self.close_phase_index:
            return False
        rejected_index = self._selected_candidate_index
        self._candidate_trials.append(
            {
                "candidate_index": rejected_index,
                "orientation_wxyz": self._orientation.tolist(),
                "outcome": outcome,
                "reason": dict(reason),
            }
        )
        self._candidate_search_index = rejected_index + 1
        if self._candidate_search_index >= len(self._orientation_candidates):
            return False
        self.robot.reset_to_default_pose()
        self._orientation = None
        self._selected_candidate_index = None
        self._phase_index = 0
        self._phase_frame = 0
        self._stable_frames = 0
        self._entry_position = None
        self._motion = None
        self._motion_time = 0.0
        self._planning_evidence = []
        return True

    def set_delivery_position(self, position: list[float]) -> None:
        if self._phase_index > self.delivery_phase_index:
            raise RuntimeError("delivery target cannot change after transfer begins")
        self._delivery = self._np.asarray(position, dtype=float)
        self._phases = self._build_phases()
        self._motion = None
        self._motion_time = 0.0

    def reset_robot(self) -> None:
        self.robot.reset_to_default_pose()
        self._phase_index = 0
        self._phase_frame = 0
        self._stable_frames = 0
        self._entry_position = None
        self._motion = None
        self._motion_time = 0.0
        self._planning_evidence = []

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
            self._apply_gripper(phase.gripper)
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
        target_orientation = self._orientation if phase.orientation_required else None
        if self._motion is None:
            self._motion, candidate_evidence = self._plan_phase(
                phase=phase,
                target_position=target_position,
            )
            evidence = {
                "phase": phase.name,
                "waypoint_count": self._motion.waypoint_count,
                "duration_seconds": self._motion.duration_seconds,
                "controlled_joint_names": list(self._motion.controlled_joint_names),
                "maximum_joint_tracking_error_radians": 0.0,
                "tracking_stall_frames": 0,
            }
            evidence.update(candidate_evidence)
            self._planning_evidence.append(evidence)
            self._planner.apply_target(self._motion, time_seconds=0.0)
        else:
            tracking_error = self._planner.maximum_joint_tracking_error()
            if tracking_error is None:
                raise CollisionFreePlanError(
                    "motion planner did not retain its applied joint target"
                )
            evidence = self._planning_evidence[-1]
            evidence["maximum_joint_tracking_error_radians"] = max(
                evidence["maximum_joint_tracking_error_radians"], tracking_error
            )
            if tracking_error > self._limits.maximum_joint_tracking_error_radians:
                evidence["tracking_stall_frames"] += 1
            else:
                self._motion_time = min(
                    self._motion_time + self._limits.physics_dt_seconds,
                    self._motion.duration_seconds,
                )
            self._planner.apply_target(self._motion, time_seconds=self._motion_time)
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
            planner_diagnostics = (
                self._planner.control_diagnostics()
                if hasattr(self._planner, "control_diagnostics")
                else None
            )
            raise WaypointConvergenceError(
                f"planned waypoint {phase.name!r} did not converge in "
                f"{self._limits.waypoint_timeout_frames} frames: "
                f"position_error_m={position_error:.6f}, "
                f"orientation_error_rad={orientation_error:.6f}, "
                f"actual_position={current_position.tolist()}, "
                f"target_position={target_position.tolist()}, "
                f"actual_orientation_wxyz={current_orientation.tolist()}, "
                f"target_orientation_wxyz="
                f"{None if target_orientation is None else target_orientation.tolist()}, "
                f"planned_duration_seconds={self._motion.duration_seconds:.6f}, "
                f"planned_waypoint_count={self._motion.waypoint_count}, "
                f"tracking_evidence={self._planning_evidence[-1]}, "
                f"planner_control={planner_diagnostics}"
            )
        return True

    def _plan_phase(
        self, *, phase: TransferPhase, target_position: Any
    ) -> tuple[Any, dict[str, Any]]:
        if not phase.orientation_required:
            try:
                return (
                    self._planner.plan_to_pose(
                        position_m=target_position,
                        orientation_wxyz=None,
                    ),
                    {},
                )
            except CollisionFreePlanError as exc:
                raise CollisionFreePlanError(f"phase={phase.name!r}; {exc}") from exc
        if self._orientation is not None:
            try:
                return (
                    self._planner.plan_to_pose(
                        position_m=target_position,
                        orientation_wxyz=self._orientation,
                    ),
                    {},
                )
            except CollisionFreePlanError as exc:
                raise CollisionFreePlanError(f"phase={phase.name!r}; {exc}") from exc

        rejections = []
        for index in range(self._candidate_search_index, len(self._orientation_candidates)):
            candidate = self._orientation_candidates[index]
            try:
                motion = self._planner.plan_to_pose(
                    position_m=target_position,
                    orientation_wxyz=candidate,
                )
            except CollisionFreePlanError as exc:
                rejections.append(
                    {
                        "candidate_index": index,
                        "orientation_wxyz": candidate.tolist(),
                        "error": str(exc),
                    }
                )
                self._candidate_trials.append(
                    {
                        "candidate_index": index,
                        "orientation_wxyz": candidate.tolist(),
                        "outcome": "planning_rejected",
                        "reason": {"error": str(exc)},
                    }
                )
                continue
            self._orientation = candidate
            self._selected_candidate_index = index
            return motion, {
                "grasp_candidate_index": index,
                "grasp_orientation_wxyz": candidate.tolist(),
                "candidate_rejections": rejections,
            }
        raise CollisionFreePlanError(
            f"phase={phase.name!r}; no grasp orientation candidate was feasible: "
            f"rejections={rejections}"
        )

    def _apply_gripper(self, action: str) -> None:
        if action == "close":
            self.robot.close_gripper()
        else:
            self.robot.open_gripper()

    def _advance(self) -> None:
        self._phase_index += 1
        self._phase_frame = 0
        self._stable_frames = 0
        self._entry_position = None
        self._motion = None
        self._motion_time = 0.0


__all__ = ["PlannedMotionLimits", "PlannedPoseTransfer"]
