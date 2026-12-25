"""Wire-level acceptance validation for one Isaac pose observation."""

from __future__ import annotations

import math
from datetime import datetime
from typing import Any


def validate_observation(
    observation: dict[str, Any],
    *,
    allowed_entity_ids: set[str],
    root_entity_id: str,
    sensor_target_entity_id: str,
    observer_entity_ids: set[str],
) -> None:
    ambiguous = observation.get("observation_kind") == "ambiguous"
    if ambiguous:
        if "entity_id" in observation:
            raise ValueError("ambiguous Isaac observation leaked a resolved entity identity")
        candidate_ids = _candidate_ids(observation, allowed_entity_ids)
        if sensor_target_entity_id not in candidate_ids:
            raise ValueError("ambiguous Isaac observation omitted the sensor target candidate")
    else:
        entity_id = str(observation.get("entity_id"))
        if entity_id not in allowed_entity_ids:
            raise ValueError("Isaac observed an entity outside the acceptance task")
    if str(observation.get("frame_entity_id")) != root_entity_id:
        raise ValueError("Isaac observation used an unexpected spatial frame")
    source_id = observation.get("observer_entity_id")
    if ambiguous:
        if str(source_id) not in observer_entity_ids:
            raise ValueError("ambiguous observation has no sensor source identity")
    elif source_id is not None and str(source_id) not in observer_entity_ids:
        raise ValueError("observation reported an unexpected sensor source identity")
    position = observation.get("position_m")
    orientation = observation.get("orientation_quaternion_xyzw")
    if not isinstance(position, list) or len(position) != 3:
        raise ValueError("Isaac observation requires a three-dimensional position")
    if not isinstance(orientation, list) or len(orientation) != 4:
        raise ValueError("Isaac observation requires an XYZW quaternion")
    try:
        vector = [float(value) for value in (*position, *orientation)]
    except (TypeError, ValueError) as exc:
        raise ValueError("Isaac observation contains a non-numeric pose") from exc
    if not all(math.isfinite(value) for value in vector):
        raise ValueError("Isaac observation contains a non-finite pose")
    try:
        observed_at = datetime.fromisoformat(str(observation.get("observed_at")))
    except ValueError as exc:
        raise ValueError("Isaac observation timestamp is invalid") from exc
    if observed_at.tzinfo is None or observed_at.utcoffset() is None:
        raise ValueError("Isaac observation timestamp must include a timezone")
    confidence = observation.get("confidence")
    if not isinstance(confidence, (int, float)) or not 0 <= float(confidence) <= 1:
        raise ValueError("Isaac observation confidence must be between zero and one")


def _candidate_ids(observation: dict[str, Any], allowed_entity_ids: set[str]) -> set[str]:
    detection_id = observation.get("detection_id")
    candidates = observation.get("identity_candidates")
    if not isinstance(detection_id, str) or not 1 <= len(detection_id) <= 128:
        raise ValueError("ambiguous Isaac observation has no bounded detection identity")
    if not isinstance(candidates, list) or not 2 <= len(candidates) <= 32:
        raise ValueError("ambiguous Isaac observation has no bounded candidate set")
    entity_ids: list[str] = []
    for candidate in candidates:
        if not isinstance(candidate, dict) or set(candidate) != {"entity_id", "likelihood"}:
            raise ValueError("ambiguous Isaac observation has a malformed candidate")
        entity_id = candidate["entity_id"]
        likelihood = candidate["likelihood"]
        if not isinstance(entity_id, str) or entity_id not in allowed_entity_ids:
            raise ValueError("ambiguous Isaac observation has an out-of-scope candidate")
        if (
            not isinstance(likelihood, (int, float))
            or isinstance(likelihood, bool)
            or not math.isfinite(float(likelihood))
            or not 0 <= float(likelihood) <= 1
        ):
            raise ValueError("ambiguous Isaac observation has an invalid likelihood")
        entity_ids.append(entity_id)
    if len(entity_ids) != len(set(entity_ids)):
        raise ValueError("ambiguous Isaac observation repeats a candidate")
    return set(entity_ids)


__all__ = ["validate_observation"]
