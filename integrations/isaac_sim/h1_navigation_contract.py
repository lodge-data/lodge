"""Validate ontology-authored parameters for one H1 navigation task."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

TASK_TYPE = "isaac.h1.navigate.v1"
MAX_SPATIAL_OUTCOME_SAMPLES = 240


@dataclass(frozen=True)
class H1NavigationSpec:
    mobile_resource_role: str
    destination_role: str
    spawn_offset_m: tuple[float, float, float]
    goal_offset_m: tuple[float, float, float]
    maximum_physics_steps: int
    observation_interval_steps: int
    position_tolerance_m: float
    minimum_upright_clearance_m: float
    additional_path_clearance_m: float
    minimum_progress_m: float
    stalled_observation_limit: int
    maximum_replans: int


def parse_h1_navigation_spec(request: dict[str, Any]) -> H1NavigationSpec:
    if request.get("task_type") != TASK_TYPE:
        raise ValueError(f"H1 runner requires task_type {TASK_TYPE!r}")
    parameters = request.get("parameters")
    if not isinstance(parameters, dict):
        raise ValueError("H1 navigation parameters must be an object")
    allowed = {
        "mobile_resource_role",
        "destination_role",
        "spawn_offset_m",
        "goal_offset_m",
        "maximum_physics_steps",
        "observation_interval_steps",
        "position_tolerance_m",
        "minimum_upright_clearance_m",
        "additional_path_clearance_m",
        "minimum_progress_m",
        "stalled_observation_limit",
        "maximum_replans",
    }
    unknown = set(parameters) - allowed
    if unknown:
        raise ValueError(f"H1 navigation parameters contain unsupported fields: {sorted(unknown)}")
    resource_role = _role(parameters.get("mobile_resource_role"), label="mobile resource")
    destination_role = _role(parameters.get("destination_role"), label="destination")
    if resource_role == destination_role:
        raise ValueError("H1 navigation roles must be distinct")
    maximum_steps = _bounded_integer(
        parameters.get("maximum_physics_steps", 2400),
        minimum=60,
        maximum=20_000,
        label="maximum_physics_steps",
    )
    observation_interval = _bounded_integer(
        parameters.get("observation_interval_steps", 20),
        minimum=1,
        maximum=maximum_steps,
        label="observation_interval_steps",
    )
    if maximum_steps // observation_interval + 2 > MAX_SPATIAL_OUTCOME_SAMPLES:
        raise ValueError("H1 navigation sample schedule exceeds the spatial outcome limit")
    return H1NavigationSpec(
        mobile_resource_role=resource_role,
        destination_role=destination_role,
        spawn_offset_m=_vector(
            parameters.get("spawn_offset_m", [0.0, 0.0, 1.05]),
            label="spawn_offset_m",
        ),
        goal_offset_m=_vector(
            parameters.get("goal_offset_m", [0.0, 0.0, 0.0]),
            label="goal_offset_m",
        ),
        maximum_physics_steps=maximum_steps,
        observation_interval_steps=observation_interval,
        position_tolerance_m=_bounded_number(
            parameters.get("position_tolerance_m", 0.2),
            minimum=0.05,
            maximum=1.0,
            label="position_tolerance_m",
        ),
        minimum_upright_clearance_m=_bounded_number(
            parameters.get("minimum_upright_clearance_m", 0.5),
            minimum=0.1,
            maximum=2.0,
            label="minimum_upright_clearance_m",
        ),
        additional_path_clearance_m=_bounded_number(
            parameters.get("additional_path_clearance_m", 0.1),
            minimum=0.01,
            maximum=2.0,
            label="additional_path_clearance_m",
        ),
        minimum_progress_m=_bounded_number(
            parameters.get("minimum_progress_m", 0.01),
            minimum=0.001,
            maximum=0.5,
            label="minimum_progress_m",
        ),
        stalled_observation_limit=_bounded_integer(
            parameters.get("stalled_observation_limit", 40),
            minimum=2,
            maximum=1_000,
            label="stalled_observation_limit",
        ),
        maximum_replans=_bounded_integer(
            parameters.get("maximum_replans", 2),
            minimum=0,
            maximum=10,
            label="maximum_replans",
        ),
    )


def _role(value: object, *, label: str) -> str:
    if not isinstance(value, str) or not 1 <= len(value) <= 64:
        raise ValueError(f"H1 navigation requires a {label} role name")
    return value


def _vector(value: object, *, label: str) -> tuple[float, float, float]:
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{label} must contain three coordinates")
    coordinates = tuple(_finite_number(component, label=label) for component in value)
    if any(abs(component) > 100 for component in coordinates):
        raise ValueError(f"{label} is outside the supported local metric range")
    return coordinates


def _bounded_integer(value: object, *, minimum: int, maximum: int, label: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be an integer between {minimum} and {maximum}")
    return value


def _bounded_number(value: object, *, minimum: float, maximum: float, label: str) -> float:
    number = _finite_number(value, label=label)
    if not minimum <= number <= maximum:
        raise ValueError(f"{label} must be between {minimum} and {maximum}")
    return number


def _finite_number(value: object, *, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label} must be numeric")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"{label} must be finite")
    return number


__all__ = [
    "H1NavigationSpec",
    "MAX_SPATIAL_OUTCOME_SAMPLES",
    "TASK_TYPE",
    "parse_h1_navigation_spec",
]
