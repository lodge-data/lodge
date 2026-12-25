"""Measured waypoint progression and bounded replanning for planar paths."""

from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Callable, Sequence
from typing import Any

try:
    from .planar_path_planner import PlanarPath, PlanarPathError
except ImportError:
    from planar_path_planner import PlanarPath, PlanarPathError

EXECUTION_SCHEMA = "lodge.planar-path-execution.v1"


class PlanarPathExecution:
    """Advance measured motion through waypoints and replan after bounded stalls."""

    def __init__(
        self,
        *,
        initial_path: PlanarPath,
        planner: Callable[[Sequence[float]], PlanarPath],
        waypoint_tolerance_m: float,
        minimum_progress_m: float,
        stalled_observation_limit: int,
        maximum_replans: int,
    ) -> None:
        if not math.isfinite(waypoint_tolerance_m) or waypoint_tolerance_m <= 0:
            raise PlanarPathError("waypoint tolerance must be finite and positive")
        if not math.isfinite(minimum_progress_m) or minimum_progress_m <= 0:
            raise PlanarPathError("minimum waypoint progress must be finite and positive")
        if (
            isinstance(stalled_observation_limit, bool)
            or not isinstance(stalled_observation_limit, int)
            or stalled_observation_limit < 2
        ):
            raise PlanarPathError("stalled observation limit must be an integer of at least 2")
        if (
            isinstance(maximum_replans, bool)
            or not isinstance(maximum_replans, int)
            or not 0 <= maximum_replans <= 10
        ):
            raise PlanarPathError("maximum replans must be between 0 and 10")
        self._planner = planner
        self._waypoint_tolerance_m = waypoint_tolerance_m
        self._minimum_progress_m = minimum_progress_m
        self._stalled_observation_limit = stalled_observation_limit
        self._maximum_replans = maximum_replans
        self._plans: list[dict[str, Any]] = []
        self._transitions: list[dict[str, Any]] = []
        self._observation_count = 0
        self._replan_count = 0
        self._path = initial_path
        self._waypoint_index = 1
        self._best_distance = math.inf
        self._stalled_observations = 0
        self._record_plan(initial_path, reason="initial", measured_start_xy_m=None)

    @property
    def reached_goal(self) -> bool:
        return self._waypoint_index >= len(self._path.waypoints_xy_m)

    @property
    def current_target_xy_m(self) -> tuple[float, float]:
        if self.reached_goal:
            return self._path.waypoints_xy_m[-1]
        return self._path.waypoints_xy_m[self._waypoint_index]

    @property
    def replan_count(self) -> int:
        return self._replan_count

    def observe(self, measured_xy_m: Sequence[float]) -> dict[str, Any]:
        measured = _point(measured_xy_m)
        self._observation_count += 1
        advanced = 0
        while not self.reached_goal and math.dist(measured, self.current_target_xy_m) <= (
            self._waypoint_tolerance_m
        ):
            reached_index = self._waypoint_index
            self._waypoint_index += 1
            advanced += 1
            self._transitions.append(
                {
                    "kind": "waypoint_reached",
                    "observation_index": self._observation_count,
                    "waypoint_index": reached_index,
                    "measured_xy_m": list(measured),
                }
            )
        if self.reached_goal:
            return {"advanced_waypoints": advanced, "replanned": False, "reached_goal": True}

        distance = math.dist(measured, self.current_target_xy_m)
        if advanced or self._best_distance - distance >= self._minimum_progress_m:
            self._best_distance = distance
            self._stalled_observations = 0
        else:
            self._best_distance = min(self._best_distance, distance)
            self._stalled_observations += 1
        replanned = False
        if self._stalled_observations >= self._stalled_observation_limit:
            if self._replan_count >= self._maximum_replans:
                raise PlanarPathError(
                    "measured motion remained stalled after the configured replanning budget"
                )
            self._replan_count += 1
            self._path = self._planner(measured)
            self._waypoint_index = 1
            self._best_distance = math.inf
            self._stalled_observations = 0
            self._record_plan(
                self._path,
                reason="measured_progress_stalled",
                measured_start_xy_m=measured,
            )
            replanned = True
        return {
            "advanced_waypoints": advanced,
            "replanned": replanned,
            "reached_goal": False,
        }

    def as_payload(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "schema": EXECUTION_SCHEMA,
            "configuration": {
                "waypoint_tolerance_m": self._waypoint_tolerance_m,
                "minimum_progress_m": self._minimum_progress_m,
                "stalled_observation_limit": self._stalled_observation_limit,
                "maximum_replans": self._maximum_replans,
            },
            "observation_count": self._observation_count,
            "replan_count": self._replan_count,
            "reached_goal": self.reached_goal,
            "plans": list(self._plans),
            "transitions": list(self._transitions),
        }
        payload["sha256"] = hashlib.sha256(
            json.dumps(payload, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
        ).hexdigest()
        return payload

    def _record_plan(
        self,
        path: PlanarPath,
        *,
        reason: str,
        measured_start_xy_m: tuple[float, float] | None,
    ) -> None:
        self._plans.append(
            {
                "sequence": len(self._plans),
                "reason": reason,
                "measured_start_xy_m": (
                    list(measured_start_xy_m) if measured_start_xy_m is not None else None
                ),
                "path": path.as_payload(),
            }
        )


def _point(value: Sequence[float]) -> tuple[float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 2:
        raise PlanarPathError("measured planar position must contain two coordinates")
    if any(
        isinstance(component, bool) or not isinstance(component, (int, float))
        for component in value
    ):
        raise PlanarPathError("measured planar position must be numeric")
    point = (float(value[0]), float(value[1]))
    if not all(math.isfinite(component) for component in point):
        raise PlanarPathError("measured planar position must be finite")
    return point


__all__ = ["EXECUTION_SCHEMA", "PlanarPathExecution"]
