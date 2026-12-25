"""Derive a deterministic Isaac stage plan from a verified neutral world scene."""

from __future__ import annotations

import re
from pathlib import Path, PurePosixPath
from typing import Any

STAGE_ROOT = "/World/LodgeWorld"


def build_stage_plan(
    scene: dict[str, Any],
    *,
    world_root: Path,
    excluded_entity_ids: set[str],
    entity_overrides: dict[str, dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Resolve verified assets and non-role entity geometry for Isaac."""

    site_model = scene.get("site_model")
    if not isinstance(site_model, dict) or site_model.get("source_format") != "glb":
        raise ValueError("Isaac world stage requires a GLB site model")
    site_asset = _asset(
        world_root,
        site_model.get("source_path"),
        site_model.get("source_sha256"),
        label="site model",
    )
    root_id = scene.get("root_frame_entity_id")
    remaining_overrides = dict(entity_overrides or {})
    entities: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    prim_paths: set[str] = set()
    for raw in scene.get("entities", []):
        if not isinstance(raw, dict) or not isinstance(raw.get("id"), str):
            raise ValueError("Isaac world stage received a malformed entity")
        entity_id = raw["id"]
        if entity_id == root_id:
            skipped.append({"entity_id": entity_id, "reason": "facility_root"})
            continue
        if entity_id in excluded_entity_ids:
            skipped.append({"entity_id": entity_id, "reason": "task_role"})
            continue
        geometry = raw.get("geometry")
        if geometry is None:
            skipped.append({"entity_id": entity_id, "reason": "no_geometry"})
            continue
        if not isinstance(geometry, dict):
            raise ValueError("Isaac world stage received malformed entity geometry")
        prim_path = f"{STAGE_ROOT}/Entities/E_{_prim_token(entity_id)}"
        if prim_path in prim_paths:
            raise ValueError("Isaac world stage entity prim paths are not unique")
        prim_paths.add(prim_path)
        planned_geometry = _geometry(geometry, world_root=world_root)
        frame = raw.get("frame")
        if not isinstance(frame, dict):
            raise ValueError("Isaac world stage entity has no resolved frame")
        override = remaining_overrides.pop(entity_id, {})
        if "dimensions_m" in override:
            if planned_geometry["kind"] != "box":
                raise ValueError("Isaac evaluator dimensions require box geometry")
            planned_geometry["dimensions_m"] = _vector(
                override["dimensions_m"], 3, "evaluator box dimensions"
            )
        entities.append(
            {
                "entity_id": entity_id,
                "canonical_name": raw.get("canonical_name"),
                "prim_path": prim_path,
                "position_m": _vector(
                    override.get("position_m", frame.get("position_m")), 3, "position"
                ),
                "orientation_quaternion_xyzw": _vector(
                    override.get(
                        "orientation_quaternion_xyzw",
                        frame.get("orientation_quaternion_xyzw"),
                    ),
                    4,
                    "orientation",
                ),
                "geometry": planned_geometry,
            }
        )
    if remaining_overrides:
        raise ValueError("Isaac evaluator overrides did not resolve to staged entities")
    return {
        "root_prim_path": STAGE_ROOT,
        "site_model": {
            "id": site_model.get("id"),
            "prim_path": f"{STAGE_ROOT}/ObservedSiteModel",
            "asset": site_asset,
        },
        "entities": entities,
        "skipped_entities": skipped,
    }


def _geometry(geometry: dict[str, Any], *, world_root: Path) -> dict[str, Any]:
    kind = geometry.get("kind")
    if kind == "box":
        return {
            "kind": "box",
            "dimensions_m": _vector(geometry.get("dimensions_m"), 3, "box dimensions"),
        }
    if kind == "glb":
        return {
            "kind": "glb",
            "asset": _asset(
                world_root,
                geometry.get("source_path"),
                geometry.get("sha256"),
                label="entity geometry",
            ),
        }
    raise ValueError(f"Isaac world stage does not support geometry kind {kind!r}")


def _asset(world_root: Path, raw_path: object, digest: object, *, label: str) -> dict[str, str]:
    if not isinstance(raw_path, str) or not raw_path:
        raise ValueError(f"Isaac world stage {label} path is missing")
    path = PurePosixPath(raw_path)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError(f"Isaac world stage {label} path is unsafe")
    resolved = (world_root.resolve() / path).resolve()
    if not resolved.is_relative_to(world_root.resolve()) or not resolved.is_file():
        raise ValueError(f"Isaac world stage {label} asset is unavailable")
    if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise ValueError(f"Isaac world stage {label} hash is invalid")
    return {"path": str(resolved), "sha256": digest}


def _prim_token(identifier: str) -> str:
    token = re.sub(r"[^A-Za-z0-9_]", "_", identifier)
    if not token:
        raise ValueError("Isaac world stage entity identity cannot form a prim path")
    return token


def _vector(value: object, length: int, label: str) -> list[float]:
    if not isinstance(value, list) or len(value) != length:
        raise ValueError(f"Isaac world stage {label} must contain {length} values")
    return [float(component) for component in value]


__all__ = ["build_stage_plan"]
