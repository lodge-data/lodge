"""Validate one ontology-authored world-observation task."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

TASK_TYPE = "isaac.world.observe.v1"
MAX_OBSERVATION_FRAMES = 10_000


@dataclass(frozen=True)
class WorldObservationSpec:
    observation_frames: int


def parse_world_observation_spec(request: dict[str, Any]) -> WorldObservationSpec:
    if request.get("task_type") != TASK_TYPE:
        raise ValueError(f"world observation runner requires task_type {TASK_TYPE!r}")
    parameters = request.get("parameters")
    if not isinstance(parameters, dict):
        raise ValueError("world observation parameters must be an object")
    allowed = {"line_of_sight_sensor", "observation_frames"}
    unknown = set(parameters) - allowed
    if unknown:
        raise ValueError(
            f"world observation parameters contain unsupported fields: {sorted(unknown)}"
        )
    if "line_of_sight_sensor" not in parameters:
        raise ValueError("world observation requires line_of_sight_sensor configuration")
    frames = parameters.get("observation_frames", 60)
    if (
        isinstance(frames, bool)
        or not isinstance(frames, int)
        or not 1 <= frames <= MAX_OBSERVATION_FRAMES
    ):
        raise ValueError(
            f"observation_frames must be an integer between 1 and {MAX_OBSERVATION_FRAMES}"
        )
    return WorldObservationSpec(observation_frames=frames)


__all__ = [
    "MAX_OBSERVATION_FRAMES",
    "TASK_TYPE",
    "WorldObservationSpec",
    "parse_world_observation_spec",
]
