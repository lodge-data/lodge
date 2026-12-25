"""Hidden physical-world fixture for the standalone Isaac acceptance run."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any

try:
    from .acceptance_request import ITEM_ID
    from .acceptance_world_inputs import ENVIRONMENT_ID
    from .evaluator_world import SCHEMA
except ImportError:
    from acceptance_request import ITEM_ID  # type: ignore[no-redef]
    from acceptance_world_inputs import ENVIRONMENT_ID  # type: ignore[no-redef]
    from evaluator_world import SCHEMA  # type: ignore[no-redef]

BELIEF_ENVIRONMENT_POSITION_M = (0.65, -0.65, 0.15)
PHYSICAL_ENVIRONMENT_POSITION_M = (0.82, -0.72, 0.2)
BELIEF_ITEM_POSITION_M = (0.4, 0.2, 0.0258)
PHYSICAL_ITEM_POSITION_M = (0.48, 0.12, 0.0258)


def stage_acceptance_evaluator_world(output_dir: Path) -> tuple[Path, str]:
    payload = {
        "entities": [
            {
                "dimensions_m": [0.24, 0.18, 0.34],
                "entity_id": ENVIRONMENT_ID,
                "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                "position_m": list(PHYSICAL_ENVIRONMENT_POSITION_M),
            },
            {
                "entity_id": ITEM_ID,
                "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                "position_m": list(PHYSICAL_ITEM_POSITION_M),
            }
        ],
        "identity_assumption": "externally_resolvable",
        "schema": SCHEMA,
        "world_id": "isaac-acceptance-hidden-world",
    }
    content = json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    path = output_dir / "evaluator-world.json"
    path.write_bytes(content)
    return path, hashlib.sha256(content).hexdigest()


def validate_hidden_environment_observation(
    observations: list[dict[str, Any]],
    expected_measurement_models: dict[str, dict[str, Any]],
) -> None:
    _validate_hidden_target_observation(
        observations,
        expected_measurement_models,
        target_id=ENVIRONMENT_ID,
        belief_position=BELIEF_ENVIRONMENT_POSITION_M,
        physical_position=PHYSICAL_ENVIRONMENT_POSITION_M,
    )


def validate_hidden_item_observation(
    observations: list[dict[str, Any]],
    expected_measurement_models: dict[str, dict[str, Any]],
) -> None:
    _validate_hidden_target_observation(
        observations,
        expected_measurement_models,
        target_id=ITEM_ID,
        belief_position=BELIEF_ITEM_POSITION_M,
        physical_position=PHYSICAL_ITEM_POSITION_M,
    )


def validate_pre_action_replan(result: dict[str, Any], *, active_perception: bool) -> None:
    report = result.get("pre_action_perception")
    if not isinstance(report, dict) or report.get("configured") is not True:
        raise ValueError("runtime did not report its pre-action perception plan")
    if report.get("target_entity_id") != ITEM_ID:
        raise ValueError("pre-action perception targeted the wrong entity")
    planned = report.get("planned_item_position_m")
    if not isinstance(planned, list) or len(planned) != 3:
        raise ValueError("pre-action perception reported no planned item pose")
    coordinates = tuple(float(value) for value in planned)
    evidence_count = report.get("evidence_count")
    if not isinstance(evidence_count, int) or evidence_count < 0:
        raise ValueError("pre-action perception reported an invalid evidence count")
    if active_perception:
        if (
            evidence_count <= 0
            or report.get("plan_changed_from_belief") is not True
            or not isinstance(report.get("selected_observer_entity_id"), str)
            or math.dist(coordinates, PHYSICAL_ITEM_POSITION_M) > 0.03
        ):
            raise ValueError("active evidence did not produce a bounded corrected pickup plan")
    elif (
        evidence_count != 0
        or report.get("plan_changed_from_belief") is not False
        or report.get("selected_observer_entity_id") is not None
        or coordinates != BELIEF_ITEM_POSITION_M
    ):
        raise ValueError("fixed-view baseline did not retain the stale pickup belief")


def _validate_hidden_target_observation(
    observations: list[dict[str, Any]],
    expected_measurement_models: dict[str, dict[str, Any]],
    *,
    target_id: str,
    belief_position: tuple[float, float, float],
    physical_position: tuple[float, float, float],
) -> None:
    rows = [
        row
        for row in observations
        if row.get("observer_entity_id") in expected_measurement_models
        and (
            str(row.get("entity_id")) == target_id
            or target_id
        in {
            candidate.get("entity_id")
            for candidate in row.get("identity_candidates", [])
            if isinstance(candidate, dict)
            }
        )
    ]
    if not rows:
        raise ValueError("Isaac emitted no hidden-world target observation")
    bounds = _noise_bounds(expected_measurement_models)
    noisy_sources: set[str] = set()
    for row in rows:
        source_id = str(row.get("observer_entity_id"))
        if source_id not in bounds:
            raise ValueError("hidden-world observation has no attested noise bound")
        position = row.get("position_m")
        if not isinstance(position, list) or len(position) != 3:
            raise ValueError("hidden-world environment observation has no metric position")
        coordinates = tuple(float(value) for value in position)
        deviations = tuple(
            abs(coordinates[axis] - physical_position[axis])
            for axis in range(3)
        )
        if any(deviation > bounds[source_id] + 1e-9 for deviation in deviations):
            raise ValueError("sensor observation exceeded its attested physical noise bound")
        if any(deviation > 1e-8 for deviation in deviations):
            noisy_sources.add(source_id)
        if math.dist(coordinates, physical_position) >= math.dist(coordinates, belief_position):
            raise ValueError("sensor observation merely replayed the Lodge belief")
    if noisy_sources != set(bounds):
        raise ValueError("acceptance did not exercise noise from every observer")


def _noise_bounds(models: dict[str, dict[str, Any]]) -> dict[str, float]:
    bounds: dict[str, float] = {}
    for observer_id, model in models.items():
        bound = model.get("position_noise_max_m")
        if (
            not isinstance(observer_id, str)
            or not isinstance(bound, (int, float))
            or isinstance(bound, bool)
        ):
            raise ValueError("runtime reported no hidden-world sensor noise bound")
        numeric_bound = float(bound)
        if not math.isfinite(numeric_bound) or numeric_bound < 0:
            raise ValueError("runtime reported an invalid hidden-world sensor noise bound")
        bounds[observer_id] = numeric_bound
    return bounds


def evaluator_environment(path: Path, digest: str) -> dict[str, str]:
    return {
        **os.environ,
        "LODGE_ISAAC_EVALUATOR_WORLD": str(path),
        "LODGE_ISAAC_EVALUATOR_WORLD_SHA256": digest,
    }


def validate_evaluator_attestation(controller_result: dict[str, Any], digest: str) -> None:
    evaluator = controller_result.get("world_scene", {}).get("evaluator_world")
    if not isinstance(evaluator, dict) or evaluator.get("sha256") != digest:
        raise ValueError("Isaac result did not attest the configured evaluator world")


__all__ = [
    "BELIEF_ENVIRONMENT_POSITION_M",
    "BELIEF_ITEM_POSITION_M",
    "PHYSICAL_ENVIRONMENT_POSITION_M",
    "PHYSICAL_ITEM_POSITION_M",
    "evaluator_environment",
    "stage_acceptance_evaluator_world",
    "validate_evaluator_attestation",
    "validate_hidden_environment_observation",
    "validate_hidden_item_observation",
    "validate_pre_action_replan",
]
