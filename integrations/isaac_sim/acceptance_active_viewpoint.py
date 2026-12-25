"""Acceptance checks for sensor viewpoint selection and executed observer motion."""

from __future__ import annotations

import math
import re
from typing import Any


def validate_sensor_fleet(
    sensors: object,
    observations: list[dict[str, Any]],
    *,
    observer_ids: tuple[str, ...],
    target_id: str,
    expected_measurement_models: dict[str, dict[str, Any]],
    expected_identity_models: dict[str, dict[str, Any]],
    active_perception: bool = True,
) -> None:
    if not isinstance(sensors, list) or len(sensors) != len(observer_ids):
        raise ValueError("runtime did not report its line-of-sight sensor fleet")
    sensors_by_observer = {
        sensor.get("observer_entity_id"): sensor for sensor in sensors if isinstance(sensor, dict)
    }
    if set(sensors_by_observer) != set(observer_ids):
        raise ValueError("runtime reported the wrong line-of-sight observers")
    if set(expected_measurement_models) != set(observer_ids):
        raise ValueError("acceptance has no governed model for every observer")
    if set(expected_identity_models) != set(observer_ids):
        raise ValueError("acceptance has no governed identity model for every observer")
    for observer_id in observer_ids:
        _validate_sensor(
            sensors_by_observer[observer_id],
            observations,
            observer_id=observer_id,
            target_id=target_id,
            expected_measurement_model=expected_measurement_models[observer_id],
            expected_identity_model=expected_identity_models[observer_id],
            active_perception=active_perception,
        )
    if active_perception and not any(
        isinstance(sensor.get("dropped_observation_count"), int)
        and sensor["dropped_observation_count"] > 0
        for sensor in sensors_by_observer.values()
    ):
        raise ValueError("runtime did not exercise configured missing sensor evidence")


def _validate_sensor(
    sensor: dict[str, Any],
    observations: list[dict[str, Any]],
    *,
    observer_id: str,
    target_id: str,
    expected_measurement_model: dict[str, Any],
    expected_identity_model: dict[str, Any],
    active_perception: bool,
) -> None:
    if not isinstance(sensor, dict):
        raise ValueError("runtime did not report its line-of-sight sensor configuration")
    if sensor.get("observer_entity_id") != observer_id:
        raise ValueError("runtime reported the wrong line-of-sight observer")
    identity_model = sensor.get("identity_model")
    if identity_model != expected_identity_model:
        raise ValueError("runtime identity model differs from the governed request")
    ambiguous = identity_model.get("kind") != "none"
    expected_resolved_ids = [] if ambiguous or not active_perception else [target_id]
    if sensor.get("observed_environment_entity_ids") != expected_resolved_ids:
        raise ValueError("runtime line-of-sight identity report leaked or omitted an entity")
    expected_assumption = "configured_candidate_sets" if ambiguous else "externally_resolvable"
    if sensor.get("identity_assumption") != expected_assumption:
        raise ValueError("runtime did not report its environment identity assumption")
    if sensor.get("raycast_query") != "physx_closest_hit":
        raise ValueError("runtime did not report a closest-hit PhysX sensor query")
    measurement_model = sensor.get("measurement_model")
    if not isinstance(measurement_model, dict):
        raise ValueError("runtime did not report its sensor measurement model")
    if measurement_model != expected_measurement_model:
        raise ValueError("runtime measurement model differs from the governed request")
    seed = measurement_model.get("seed")
    if not isinstance(seed, int) or isinstance(seed, bool):
        raise ValueError("runtime did not attest its sensor measurement seed")
    dropout_probability = measurement_model.get("dropout_probability")
    noise_bound = measurement_model.get("position_noise_max_m")
    if (
        not isinstance(dropout_probability, (int, float))
        or isinstance(dropout_probability, bool)
        or not math.isfinite(float(dropout_probability))
        or not 0 < float(dropout_probability) < 1
        or not isinstance(noise_bound, (int, float))
        or isinstance(noise_bound, bool)
        or not math.isfinite(float(noise_bound))
        or float(noise_bound) <= 0
    ):
        raise ValueError("runtime did not exercise bounded sensor imperfection")
    if not isinstance(sensor.get("sample_count"), int) or sensor["sample_count"] <= 0:
        raise ValueError("runtime did not execute the configured line-of-sight sensor")
    checks = sensor.get("target_check_count")
    limit = sensor.get("target_check_limit")
    if not isinstance(checks, int) or not isinstance(limit, int) or not 0 < checks <= limit:
        raise ValueError("runtime did not report bounded line-of-sight sensor work")
    sourced_targets = [
        row
        for row in observations
        if row.get("observer_entity_id") == observer_id
        and (
            row.get("entity_id") == target_id
            or target_id
            in {
                candidate.get("entity_id")
                for candidate in row.get("identity_candidates", [])
                if isinstance(candidate, dict)
            }
        )
    ]
    if active_perception and not sourced_targets:
        raise ValueError("runtime emitted no target evidence from one configured observer")
    if not active_perception and sourced_targets:
        raise ValueError("fixed-view baseline unexpectedly observed the hidden target")
    if ambiguous and active_perception:
        expected_sets = identity_model.get("candidate_sets")
        if not isinstance(expected_sets, list) or any(
            row.get("observation_kind") != "ambiguous"
            or not any(
                row.get("detection_id") == expected.get("detection_id")
                and row.get("identity_candidates") == expected.get("candidates")
                for expected in expected_sets
                if isinstance(expected, dict)
            )
            for row in sourced_targets
        ):
            raise ValueError("runtime emitted ambiguity different from its governed model")
    elif any(row.get("observation_kind") == "ambiguous" for row in sourced_targets):
        raise ValueError("runtime emitted unconfigured identity ambiguity")
    candidates = sensor.get("measurement_candidate_count")
    emitted = sensor.get("emitted_observation_count")
    dropped = sensor.get("dropped_observation_count")
    ambiguous_count = sensor.get("ambiguous_observation_count")
    if (
        not isinstance(candidates, int)
        or not isinstance(emitted, int)
        or not isinstance(dropped, int)
        or emitted < len(sourced_targets)
        or (active_perception and emitted <= 0)
        or candidates != emitted + dropped
        or not isinstance(ambiguous_count, int)
        or ambiguous_count
        != (len(sourced_targets) if ambiguous and active_perception else 0)
    ):
        raise ValueError("runtime did not account for emitted and missing sensor evidence")
    dropout_digest = sensor.get("dropped_measurements_sha256")
    if not isinstance(dropout_digest, str) or not re.fullmatch(r"[0-9a-f]{64}", dropout_digest):
        raise ValueError("runtime did not attest its exact missing measurement set")

    viewpoint = sensor.get("active_viewpoint")
    if not active_perception:
        if viewpoint is not None:
            raise ValueError("fixed-view baseline reported active observer motion")
        if any(row.get("entity_id") == observer_id for row in observations):
            raise ValueError("fixed-view baseline emitted observer-motion evidence")
        return
    if not isinstance(viewpoint, dict):
        raise ValueError("runtime did not report its selected active viewpoint")
    if viewpoint.get("planning_source") != "frozen_world_snapshot":
        raise ValueError("active viewpoint was not attributed to the frozen belief")
    if viewpoint.get("motion_model") != "kinematic_straight_line_belief_box_screened":
        raise ValueError("active viewpoint reported an unexpected motion model")
    expected_visible_ids = [] if ambiguous else [target_id]
    expected_detection_ids = (
        sorted(row["detection_id"] for row in identity_model["candidate_sets"])
        if ambiguous
        else []
    )
    if (
        viewpoint.get("visible_target_entity_ids") != expected_visible_ids
        or viewpoint.get("visible_target_detection_ids") != expected_detection_ids
    ):
        raise ValueError("active viewpoint leaked or omitted its selected target identity")
    digest = viewpoint.get("planning_input_sha256")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError("active viewpoint has no planning-input attestation")
    position = _vector(viewpoint.get("position_m"), 3, "selected viewpoint position")
    _vector(viewpoint.get("orientation_quaternion_xyzw"), 4, "selected viewpoint orientation")
    motion_frames = viewpoint.get("motion_frames")
    if not isinstance(motion_frames, int) or motion_frames <= 0:
        raise ValueError("active viewpoint did not report bounded observer motion")
    observer_rows = [row for row in observations if row.get("entity_id") == observer_id]
    if not observer_rows:
        raise ValueError("runtime emitted no observer motion evidence")
    final_position = _vector(observer_rows[-1].get("position_m"), 3, "final observer position")
    if math.dist(position, final_position) > 1e-4:
        raise ValueError("observer did not reach the selected active viewpoint")


def _vector(value: object, length: int, label: str) -> tuple[float, ...]:
    if not isinstance(value, list) or len(value) != length:
        raise ValueError(f"{label} must contain {length} values")
    result = tuple(float(component) for component in value)
    if not all(math.isfinite(component) for component in result):
        raise ValueError(f"{label} must be finite")
    return result


__all__ = ["validate_sensor_fleet"]
