"""Validated spatial values from ontology-bound simulation entities."""

from __future__ import annotations

import math
from typing import Any


def entity_position(entity: dict[str, Any], *, label: str) -> list[float]:
    frame = entity.get("frame")
    value = frame.get("position_m") if isinstance(frame, dict) else None
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{label} has no three-dimensional position")
    result = [float(component) for component in value]
    if not all(math.isfinite(component) for component in result):
        raise ValueError(f"{label} position must be finite")
    return result


def entity_orientation_wxyz(entity: dict[str, Any], *, label: str) -> list[float]:
    frame = entity.get("frame")
    value = frame.get("orientation_quaternion_xyzw") if isinstance(frame, dict) else None
    if not isinstance(value, list) or len(value) != 4:
        raise ValueError(f"{label} has no orientation quaternion")
    xyzw = [float(component) for component in value]
    norm = math.sqrt(sum(component * component for component in xyzw))
    if not math.isfinite(norm) or norm < 1e-9:
        raise ValueError(f"{label} orientation quaternion is invalid")
    xyzw = [component / norm for component in xyzw]
    return [xyzw[3], xyzw[0], xyzw[1], xyzw[2]]


def entity_dimensions(entity: dict[str, Any], *, label: str) -> list[float]:
    geometry = entity.get("geometry")
    value = geometry.get("dimensions_m") if isinstance(geometry, dict) else None
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{label} requires box dimensions")
    result = [float(component) for component in value]
    if not all(math.isfinite(component) and 0.001 <= component <= 10.0 for component in result):
        raise ValueError(f"{label} dimensions are outside supported bounds")
    return result


__all__ = ["entity_dimensions", "entity_orientation_wxyz", "entity_position"]
