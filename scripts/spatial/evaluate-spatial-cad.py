#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "numpy>=1.26,<3",
#   "scipy>=1.14,<2",
#   "trimesh>=4.10,<5",
# ]
# ///
"""Measure reconstructed CAD surfaces against their observed source scan."""

from __future__ import annotations

import argparse
import json
import math
from pathlib import Path
from typing import Any

import numpy as np
import trimesh
from scipy.spatial import cKDTree


def _source_mesh(path: Path, source_up: str) -> trimesh.Trimesh:
    scene = trimesh.load(path, force="scene")
    geometries = tuple(scene.dump())
    if len(geometries) != 1:
        raise ValueError(f"expected one source mesh, found {len(geometries)}")
    mesh = geometries[0].copy()
    if source_up == "y":
        vertices = mesh.vertices.copy()
        mesh.vertices = np.column_stack((vertices[:, 0], -vertices[:, 2], vertices[:, 1]))
    return mesh


def _transform(position: list[float], orientation: list[float]) -> np.ndarray:
    yaw = math.radians(float(orientation[2]))
    return np.array(
        [
            [math.cos(yaw), -math.sin(yaw), 0.0, position[0]],
            [math.sin(yaw), math.cos(yaw), 0.0, position[1]],
            [0.0, 0.0, 1.0, position[2]],
            [0.0, 0.0, 0.0, 1.0],
        ]
    )


def _entity_mesh(cad_dir: Path, entity: dict[str, Any]) -> trimesh.Trimesh:
    scene = trimesh.load(cad_dir / entity["geometry_path"], force="scene")
    meshes = list(scene.dump())
    if not meshes:
        raise ValueError(f"{entity['name']} contains no mesh")
    mesh = trimesh.util.concatenate(meshes)
    mesh.apply_transform(_transform(entity["position_m"], entity["orientation_degrees"]))
    return mesh


def evaluate(
    source_path: Path,
    cad_dir: Path,
    output_path: Path,
    *,
    source_up: str,
    source_samples: int,
    entity_samples: int,
) -> dict[str, Any]:
    rng = np.random.default_rng(104729)
    source = _source_mesh(source_path, source_up)
    source_points, _ = trimesh.sample.sample_surface(source, source_samples, seed=rng)
    tree = cKDTree(source_points)
    manifest = json.loads((cad_dir / "cad-manifest.json").read_text())
    results: list[dict[str, Any]] = []
    all_distances: list[np.ndarray] = []
    for entity in manifest["entities"]:
        mesh = _entity_mesh(cad_dir, entity)
        points, _ = trimesh.sample.sample_surface(mesh, entity_samples, seed=rng)
        distances, _ = tree.query(points, workers=-1)
        all_distances.append(distances)
        results.append(
            {
                "name": entity["name"],
                "entity_type": entity["entity_type"],
                "samples": len(points),
                "median_distance_m": float(np.median(distances)),
                "p90_distance_m": float(np.quantile(distances, 0.9)),
                "within_0_05_m": float(np.mean(distances <= 0.05)),
                "within_0_10_m": float(np.mean(distances <= 0.10)),
                "within_0_20_m": float(np.mean(distances <= 0.20)),
            }
        )
    combined = np.concatenate(all_distances)
    output = {
        "source": str(source_path),
        "cad_manifest": str(cad_dir / "cad-manifest.json"),
        "method": "deterministic CAD surface samples to nearest observed scan surface sample",
        "source_samples": source_samples,
        "entity_samples": entity_samples,
        "summary": {
            "median_distance_m": float(np.median(combined)),
            "p90_distance_m": float(np.quantile(combined, 0.9)),
            "within_0_05_m": float(np.mean(combined <= 0.05)),
            "within_0_10_m": float(np.mean(combined <= 0.10)),
            "within_0_20_m": float(np.mean(combined <= 0.20)),
        },
        "entities": results,
    }
    output_path.write_text(json.dumps(output, indent=2))
    return output


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path)
    parser.add_argument("cad_dir", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--source-up", choices=("y", "z"), default="y")
    parser.add_argument("--source-samples", type=int, default=400_000)
    parser.add_argument("--entity-samples", type=int, default=1_500)
    args = parser.parse_args()
    output = evaluate(
        args.source,
        args.cad_dir,
        args.output,
        source_up=args.source_up,
        source_samples=args.source_samples,
        entity_samples=args.entity_samples,
    )
    print(json.dumps(output["summary"], indent=2))


if __name__ == "__main__":
    main()
