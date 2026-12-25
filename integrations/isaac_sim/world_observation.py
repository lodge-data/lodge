"""Create ontology-bound observations from measured USD world transforms."""

from __future__ import annotations

import math
from datetime import datetime, timezone
from typing import Any


def world_observation(
    stage: Any,
    *,
    prim_path: str,
    entity_id: str,
    frame_entity_id: str,
    observer_entity_id: str | None = None,
    confidence: float = 1.0,
) -> dict[str, Any]:
    """Return one normalized observation for a verified entity prim."""

    from pxr import UsdGeom

    prim = stage.GetPrimAtPath(prim_path)
    if not prim.IsValid():
        raise RuntimeError(f"Isaac prim is unavailable: {prim_path}")
    transform = UsdGeom.XformCache().GetLocalToWorldTransform(prim)
    translation = transform.ExtractTranslation()
    quaternion = transform.ExtractRotationQuat()
    imaginary = quaternion.GetImaginary()
    orientation = normalized_quaternion_xyzw(
        [
            float(imaginary[0]),
            float(imaginary[1]),
            float(imaginary[2]),
            float(quaternion.GetReal()),
        ]
    )
    observation = {
        "entity_id": entity_id,
        "frame_entity_id": frame_entity_id,
        "position_m": [float(translation[0]), float(translation[1]), float(translation[2])],
        "orientation_quaternion_xyzw": orientation,
        "observed_at": datetime.now(timezone.utc).isoformat(),
        "confidence": confidence,
    }
    if observer_entity_id is not None:
        observation["observer_entity_id"] = observer_entity_id
    return observation


def normalized_quaternion_xyzw(components: list[float]) -> list[float]:
    norm = math.sqrt(sum(component * component for component in components))
    if not math.isfinite(norm) or norm < 1e-9:
        raise RuntimeError("Isaac emitted an invalid world orientation")
    return [component / norm for component in components]


__all__ = ["normalized_quaternion_xyzw", "world_observation"]
