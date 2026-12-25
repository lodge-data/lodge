#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "cadquery>=2.6,<3",
#   "numpy>=1.26,<3",
#   "trimesh>=4.10,<5",
# ]
# ///
"""Compile agent-authored spatial CAD specs into entity-owned GLB assets."""

from __future__ import annotations

import argparse
import json
import math
import re
from pathlib import Path
from typing import Any

from spatial_cad_export import export_entity


def _slug(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-") or "entity"


def _local_to_scan_position(position: list[float], axis_degrees: float) -> list[float]:
    angle = math.radians(axis_degrees)
    u, v, z = map(float, position)
    return [
        u * math.cos(angle) - v * math.sin(angle),
        u * math.sin(angle) + v * math.cos(angle),
        z,
    ]


def build(spec_path: Path, output_dir: Path) -> dict[str, Any]:
    source = json.loads(spec_path.read_text())
    axis_degrees = float(source["manhattan_axis_degrees"])
    entities = source.get("entities")
    if not isinstance(entities, list) or not entities:
        raise ValueError("CAD spec must contain a non-empty entities array")
    output_dir.mkdir(parents=True, exist_ok=True)
    output_entities: list[dict[str, Any]] = []
    for index, entity in enumerate(entities):
        if not isinstance(entity, dict):
            raise ValueError(f"entity {index} must be an object")
        name = str(entity["name"])
        geometry_path = f"{index:03d}-{_slug(name)}.glb"
        metrics = export_entity(entity, output_dir / geometry_path)
        output_entities.append(
            {
                "name": name,
                "entity_type": entity["entity_type"],
                "geometry": entity["geometry"],
                "geometry_path": geometry_path,
                "position_m": _local_to_scan_position(entity["position_m"], axis_degrees),
                "orientation_degrees": [0.0, 0.0, axis_degrees],
                "confidence": float(entity["confidence"]),
                "evidence": entity["evidence"],
                **metrics,
            }
        )
    manifest = {
        "name": source["name"],
        "source_model_id": source["source_model_id"],
        "source_file_id": source["source_file_id"],
        "manhattan_axis_degrees": axis_degrees,
        "entities": output_entities,
    }
    (output_dir / "cad-manifest.json").write_text(json.dumps(manifest, indent=2))
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("spec", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    manifest = build(args.spec, args.output)
    print(
        json.dumps(
            {
                "output": str(args.output),
                "entities": len(manifest["entities"]),
                "parts": sum(entity["parts"] for entity in manifest["entities"]),
                "triangles": sum(entity["triangles"] for entity in manifest["entities"]),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
