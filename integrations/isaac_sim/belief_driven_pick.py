"""Belief-facing pose selection for physics-backed pick execution."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class PreActionPerceptionConfig:
    target_entity_id: str
    frames: int


@dataclass
class PoseEvidence:
    target_entity_id: str
    rows: list[dict[str, Any]] = field(default_factory=list)

    def retain(self, observation: dict[str, Any]) -> None:
        if observation.get("entity_id") != self.target_entity_id:
            return
        position = observation.get("position_m")
        confidence = observation.get("confidence")
        observer_id = observation.get("observer_entity_id")
        if (
            not isinstance(position, list)
            or len(position) != 3
            or not all(
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(float(value))
                for value in position
            )
            or not isinstance(confidence, (int, float))
            or isinstance(confidence, bool)
            or not isinstance(observer_id, str)
        ):
            raise ValueError("pre-action pose evidence is malformed")
        self.rows.append(observation)

    def selected(self) -> dict[str, Any] | None:
        if not self.rows:
            return None
        return max(
            enumerate(self.rows),
            key=lambda item: (float(item[1]["confidence"]), item[0]),
        )[1]


class _PositionArray:
    def __init__(self, position_m: list[float], numpy_module: Any):
        self._position_m = position_m
        self._numpy = numpy_module

    def numpy(self) -> Any:
        return self._numpy.asarray([self._position_m], dtype=float)


class BeliefPoseView:
    """Expose a governed planned pose while forwarding physical mutations."""

    def __init__(self, physical_prim: Any, position_m: list[float], numpy_module: Any):
        self._physical_prim = physical_prim
        self._position = _PositionArray(position_m, numpy_module)
        self._use_physical = False

    def get_world_poses(self) -> tuple[Any, Any]:
        physical_position, orientation = self._physical_prim.get_world_poses()
        if self._use_physical:
            return physical_position, orientation
        return self._position, orientation

    def use_physical_pose(self) -> None:
        self._use_physical = True

    def set_world_poses(self, *args: Any, **kwargs: Any) -> Any:
        return self._physical_prim.set_world_poses(*args, **kwargs)


def pre_action_perception_config(
    request: dict[str, Any], scene: dict[str, Any]
) -> PreActionPerceptionConfig | None:
    parameters = request.get("parameters")
    raw = parameters.get("pre_action_perception") if isinstance(parameters, dict) else None
    if raw is None:
        return None
    if not isinstance(raw, dict) or set(raw) != {"target_role", "frames"}:
        raise ValueError("pre-action perception requires target_role and frames")
    role = raw["target_role"]
    role_ids = scene.get("roles", {}).get(role) if isinstance(role, str) else None
    if not isinstance(role_ids, list) or len(role_ids) != 1:
        raise ValueError("pre-action perception target role must resolve to one entity")
    frames = raw["frames"]
    if not isinstance(frames, int) or isinstance(frames, bool) or not 1 <= frames <= 10_000:
        raise ValueError("pre-action perception frames must be between 1 and 10000")
    return PreActionPerceptionConfig(target_entity_id=role_ids[0], frames=frames)


__all__ = [
    "BeliefPoseView",
    "PoseEvidence",
    "PreActionPerceptionConfig",
    "pre_action_perception_config",
]
