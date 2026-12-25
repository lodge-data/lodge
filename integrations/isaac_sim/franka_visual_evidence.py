"""Replay evidence captured from a physically executing Franka transfer."""

from __future__ import annotations

import math
from typing import Any

try:
    from .franka_grasp import rigid_pose
    from .spatial_visual_evidence import (
        MAX_CONTACT_EVENTS,
        MAX_VISUAL_SAMPLES,
        EntityTrajectoryRecorder,
        LocalNodePose,
        spatial_contact_event,
        spatial_outcome_payload,
    )
except ImportError:
    from franka_grasp import rigid_pose
    from spatial_visual_evidence import (
        MAX_CONTACT_EVENTS,
        MAX_VISUAL_SAMPLES,
        EntityTrajectoryRecorder,
        LocalNodePose,
        spatial_contact_event,
        spatial_outcome_payload,
    )

_CONTACT_KINDS = {
    "payload_grasp": "grasp",
    "payload_proximity": "proximity",
    "premature_payload_contact": "collision",
    "payload_unresolved_contact": "contact",
}


class FrankaTransferVisualEvidence:
    def __init__(
        self,
        *,
        manipulator_entity_id: str,
        payload_entity_id: str,
        robot: Any,
        payload_rigid: Any,
        physics_dt_seconds: float,
        maximum_steps: int,
    ) -> None:
        if not math.isfinite(physics_dt_seconds) or physics_dt_seconds <= 0:
            raise ValueError("Franka visual evidence requires a positive physics timestep")
        self._entity_ids = (manipulator_entity_id, payload_entity_id)
        self._physics_dt_seconds = physics_dt_seconds
        self._sample_interval = max(1, math.ceil(maximum_steps / (MAX_VISUAL_SAMPLES - 1)))
        self._trajectory = EntityTrajectoryRecorder(
            {
                manipulator_entity_id: lambda: _pose(robot),
                payload_entity_id: lambda: _pose(payload_rigid),
            }
        )
        self._contacts: list[dict[str, Any]] = []
        self._trajectory.append(0.0)

    def record_step(self, step: int) -> None:
        if step > 0 and step % self._sample_interval == 0:
            self._trajectory.append(step * self._physics_dt_seconds)

    def record_contact(
        self,
        *,
        step: int,
        classification: str,
        points: list[dict[str, Any]],
    ) -> None:
        kind = _CONTACT_KINDS.get(classification)
        if kind is None or not points or len(self._contacts) >= MAX_CONTACT_EVENTS:
            return
        point = max(points, key=_impulse_magnitude)
        self._contacts.append(
            spatial_contact_event(
                offset_seconds=step * self._physics_dt_seconds,
                entity_ids=self._entity_ids,
                position_m=point["position_m"],
                normal_xyz=point.get("normal"),
                impulse_xyz=point.get("impulse"),
                kind=kind,
            )
        )

    def outcome(self, *, frame_entity_id: str, steps: int) -> dict[str, Any]:
        duration_seconds = steps * self._physics_dt_seconds
        self._trajectory.append(duration_seconds)
        return spatial_outcome_payload(
            frame_entity_id=frame_entity_id,
            duration_seconds=duration_seconds,
            trajectories=self._trajectory.as_payload(duration_seconds=duration_seconds),
            contacts=self._contacts,
        )


def _pose(rigid_prim: Any) -> LocalNodePose:
    position, orientation = rigid_pose(rigid_prim)
    return LocalNodePose(
        position_m=tuple(position),
        orientation_quaternion_xyzw=tuple(orientation),
    )


def _impulse_magnitude(point: dict[str, Any]) -> float:
    impulse = point.get("impulse")
    if not isinstance(impulse, list) or len(impulse) != 3:
        return 0.0
    return math.sqrt(sum(float(component) ** 2 for component in impulse))


__all__ = ["FrankaTransferVisualEvidence"]
