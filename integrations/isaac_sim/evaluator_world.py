"""Deployment-local physical truth for active-perception evaluation."""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
from pathlib import Path
from typing import Any

try:
    from .world_scene_stage import instantiate_world_scene
    from .world_scene_validation import positive_vector, quaternion, uuid_string, vector
except ImportError:
    from world_scene_stage import instantiate_world_scene  # type: ignore[no-redef]
    from world_scene_validation import (  # type: ignore[no-redef]
        positive_vector,
        quaternion,
        uuid_string,
        vector,
    )

SCHEMA = "lodge.isaac-evaluator-world.v1"
MAX_MANIFEST_BYTES = 1024 * 1024
MAX_ENTITIES = 10_000
_WORLD_ID = re.compile(r"^[A-Za-z0-9_-]{1,128}$")


def instantiate_physical_world(
    stage: Any,
    scene: dict[str, Any],
    *,
    request_path: Path,
    excluded_entity_ids: set[str],
    app_utils: Any,
    simulation_app: Any,
) -> dict[str, Any]:
    """Instantiate belief geometry, optionally placed by hidden evaluator truth."""

    configured = _load_from_environment(scene)
    world_overrides = (
        {
            entity_id: override
            for entity_id, override in configured["entity_overrides"].items()
            if entity_id not in excluded_entity_ids
        }
        if configured
        else None
    )
    world_stage = instantiate_world_scene(
        stage,
        scene,
        request_path=request_path,
        excluded_entity_ids=excluded_entity_ids,
        entity_overrides=world_overrides,
        app_utils=app_utils,
        simulation_app=simulation_app,
    )
    world_stage["evaluator_world"] = (
        {
            "world_id": configured["world_id"],
            "sha256": configured["sha256"],
            "entity_override_count": len(configured["entity_overrides"]),
            "applied_entity_override_count": len(world_overrides or {}),
            "identity_assumption": configured["identity_assumption"],
        }
        if configured
        else None
    )
    return world_stage


def evaluator_entity_override(
    scene: dict[str, Any], entity_id: str
) -> dict[str, Any] | None:
    configured = _load_from_environment(scene)
    if configured is None:
        return None
    override = configured["entity_overrides"].get(entity_id)
    return dict(override) if override is not None else None


def _load_from_environment(scene: dict[str, Any]) -> dict[str, Any] | None:
    raw_path = os.environ.get("LODGE_ISAAC_EVALUATOR_WORLD")
    expected_hash = os.environ.get("LODGE_ISAAC_EVALUATOR_WORLD_SHA256")
    if raw_path is None and expected_hash is None:
        return None
    if not raw_path or not expected_hash:
        raise ValueError("evaluator world path and SHA-256 must be configured together")
    if not re.fullmatch(r"[0-9a-f]{64}", expected_hash):
        raise ValueError("evaluator world SHA-256 must be lowercase hexadecimal")
    path = Path(raw_path)
    if path.is_symlink() or not path.is_file():
        raise ValueError("evaluator world manifest is unavailable or unsafe")
    content = path.read_bytes()
    if not content or len(content) > MAX_MANIFEST_BYTES:
        raise ValueError("evaluator world manifest has an invalid size")
    if hashlib.sha256(content).hexdigest() != expected_hash:
        raise ValueError("evaluator world manifest hash does not match deployment configuration")
    try:
        payload = json.loads(content)
    except json.JSONDecodeError as exc:
        raise ValueError("evaluator world manifest is not valid JSON") from exc
    if not isinstance(payload, dict) or _canonical_json(payload) != content:
        raise ValueError("evaluator world manifest must be a canonical JSON object")
    return _validated_world(
        payload,
        digest=expected_hash,
        scene=scene,
    )


def _validated_world(
    payload: dict[str, Any],
    *,
    digest: str,
    scene: dict[str, Any],
) -> dict[str, Any]:
    if set(payload) != {"schema", "world_id", "identity_assumption", "entities"}:
        raise ValueError("evaluator world manifest has unsupported fields")
    if payload.get("schema") != SCHEMA:
        raise ValueError("evaluator world manifest schema is unsupported")
    world_id = payload.get("world_id")
    if not isinstance(world_id, str) or not _WORLD_ID.fullmatch(world_id):
        raise ValueError("evaluator world id is invalid")
    identity_assumption = payload.get("identity_assumption")
    if identity_assumption != "externally_resolvable":
        raise ValueError("evaluator world requires externally resolvable entity identity")
    raw_entities = payload.get("entities")
    if not isinstance(raw_entities, list) or not 1 <= len(raw_entities) <= MAX_ENTITIES:
        raise ValueError("evaluator world must contain a bounded non-empty entity list")
    root_id = scene.get("root_frame_entity_id")
    belief_entities = {
        entity["id"]: entity
        for entity in scene.get("entities", [])
        if isinstance(entity, dict)
        and isinstance(entity.get("id"), str)
        and entity.get("id") != root_id
        and entity.get("geometry") is not None
    }
    overrides: dict[str, dict[str, Any]] = {}
    for raw in raw_entities:
        if not isinstance(raw, dict):
            raise ValueError("evaluator world entity is malformed")
        scoped_id = uuid_string(raw.get("entity_id"), label="evaluator entity id")
        belief = belief_entities.get(scoped_id)
        if belief is None:
            raise ValueError("evaluator world references an entity outside the observable belief")
        entity_id, override = _entity_override(raw, belief=belief)
        if entity_id in overrides:
            raise ValueError("evaluator world contains duplicate entity identities")
        overrides[entity_id] = override
    return {
        "world_id": world_id,
        "sha256": digest,
        "identity_assumption": identity_assumption,
        "entity_overrides": overrides,
    }


def _entity_override(raw: object, *, belief: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    if not isinstance(raw, dict):
        raise ValueError("evaluator world entity is malformed")
    allowed = {"entity_id", "position_m", "orientation_quaternion_xyzw", "dimensions_m"}
    if not set(raw) <= allowed or "entity_id" not in raw or "position_m" not in raw:
        raise ValueError("evaluator world entity has unsupported or missing fields")
    entity_id = uuid_string(raw["entity_id"], label="evaluator entity id")
    position = vector(raw["position_m"], length=3, label="evaluator entity position")
    if not all(math.isfinite(value) and abs(value) <= 1_000_000 for value in position):
        raise ValueError("evaluator world entity position is outside local metric bounds")
    override: dict[str, Any] = {
        "position_m": position,
        "orientation_quaternion_xyzw": quaternion(
            raw.get("orientation_quaternion_xyzw", [0.0, 0.0, 0.0, 1.0])
        ),
    }
    if "dimensions_m" in raw:
        geometry = belief.get("geometry")
        if not isinstance(geometry, dict) or geometry.get("kind") != "box":
            raise ValueError("evaluator dimensions can override only belief box geometry")
        dimensions = positive_vector(raw["dimensions_m"], label="evaluator box dimensions")
        if any(value > 1_000_000 for value in dimensions):
            raise ValueError("evaluator box dimensions are outside local metric bounds")
        override["dimensions_m"] = dimensions
    return entity_id, override


def _canonical_json(payload: dict[str, Any]) -> bytes:
    return json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")


__all__ = ["SCHEMA", "evaluator_entity_override", "instantiate_physical_world"]
