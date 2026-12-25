#!/usr/bin/env -S uv run --script
# /// script
# requires-python = ">=3.12"
# dependencies = [
#   "matplotlib>=3.10,<4",
#   "moderngl>=5.12,<6",
#   "numpy>=1.26,<2",
#   "pillow>=11,<13",
#   "scipy>=1.14,<2",
#   "trimesh>=4.10,<5",
# ]
# ///
"""Trace evidence-backed entity meshes from a scanned GLB.

The trace retains source triangles. It does not hallucinate hidden surfaces or
replace irregular geometry with bounding boxes. The output manifest records
the exact source-face ranges used for every generated entity GLB.
"""

from __future__ import annotations

import argparse
import json
import math
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import matplotlib.pyplot as plt
import numpy as np
import trimesh
from spatial_trace_render import render_source_views

HORIZONTAL_NORMAL_Z = 0.86
VERTICAL_NORMAL_Z = 0.22


@dataclass(frozen=True)
class StructuralTrace:
    selected: np.ndarray
    floor_z: float
    ceiling_z: float
    axis_degrees: float
    wall_planes: list[dict[str, float]]


def _load_mesh(source: Path, *, source_up: str) -> trimesh.Trimesh:
    scene = trimesh.load(source, force="scene")
    geometries = tuple(scene.dump())
    if len(geometries) != 1:
        raise ValueError(
            "scan tracing currently requires one textured mesh; "
            f"source contains {len(geometries)} geometries"
        )
    mesh = geometries[0].copy()
    if source_up == "y":
        vertices = mesh.vertices.copy()
        mesh.vertices = np.column_stack((vertices[:, 0], -vertices[:, 2], vertices[:, 1]))
    mesh.remove_infinite_values()
    mesh.remove_unreferenced_vertices()
    mesh.fix_normals()
    if len(mesh.faces) == 0:
        raise ValueError("source GLB contains no triangle mesh")
    return mesh


def _strongest_horizontal_pair(mesh: trimesh.Trimesh) -> tuple[float, float]:
    centers = mesh.triangles_center
    normals = mesh.face_normals
    areas = mesh.area_faces
    horizontal = np.abs(normals[:, 2]) > HORIZONTAL_NORMAL_Z
    z_min, z_max = mesh.bounds[:, 2]
    bins = np.arange(z_min, z_max + 0.035, 0.035)
    histogram, _ = np.histogram(centers[horizontal, 2], bins=bins, weights=areas[horizontal])
    peaks: list[tuple[float, float]] = []
    for index in range(1, len(histogram) - 1):
        if (
            histogram[index] >= histogram[index - 1]
            and histogram[index] >= histogram[index + 1]
            and histogram[index] > 0.15
        ):
            peaks.append(((bins[index] + bins[index + 1]) / 2, histogram[index]))
    pairs = [
        (left_area + right_area, left_z, right_z)
        for left_z, left_area in peaks
        for right_z, right_area in peaks
        if 2.0 <= right_z - left_z <= 3.3
    ]
    if not pairs:
        raise ValueError("could not resolve an evidence-backed floor and ceiling pair")
    _, floor_z, ceiling_z = max(pairs)
    return float(floor_z), float(ceiling_z)


def _trace_structure(mesh: trimesh.Trimesh) -> StructuralTrace:
    centers = mesh.triangles_center
    normals = mesh.face_normals
    areas = mesh.area_faces
    floor_z, ceiling_z = _strongest_horizontal_pair(mesh)
    horizontal = np.abs(normals[:, 2]) > HORIZONTAL_NORMAL_Z
    selected = horizontal & (
        (np.abs(centers[:, 2] - floor_z) < 0.075) | (np.abs(centers[:, 2] - ceiling_z) < 0.09)
    )

    vertical = np.abs(normals[:, 2]) < VERTICAL_NORMAL_Z
    angles = np.arctan2(normals[vertical, 1], normals[vertical, 0])
    base = np.angle(np.sum(areas[vertical] * np.exp(4j * angles))) / 4
    wall_planes: list[dict[str, float]] = []
    for axis_index in range(2):
        theta = base + axis_index * math.pi / 2
        axis = np.array([math.cos(theta), math.sin(theta)])
        alignment = np.abs(normals[:, :2] @ axis)
        eligible = (
            vertical
            & (alignment > math.cos(math.radians(14)))
            & (centers[:, 2] > floor_z - 0.12)
            & (centers[:, 2] < ceiling_z + 0.12)
        )
        offsets = centers[:, :2] @ axis
        bins = np.arange(offsets[eligible].min(), offsets[eligible].max() + 0.06, 0.06)
        histogram, _ = np.histogram(offsets[eligible], bins=bins, weights=areas[eligible])
        for index in range(1, len(histogram) - 1):
            if (
                histogram[index] < 0.18
                or histogram[index] < histogram[index - 1]
                or histogram[index] < histogram[index + 1]
            ):
                continue
            offset = (bins[index] + bins[index + 1]) / 2
            members = eligible & (np.abs(offsets - offset) < 0.075)
            vertices = mesh.vertices[np.unique(mesh.faces[members])]
            tangent = np.array([-axis[1], axis[0]])
            height_span = np.ptp(vertices[:, 2])
            length_span = np.ptp(vertices[:, :2] @ tangent)
            area = areas[members].sum()
            if height_span < 1.65 or length_span < 0.65 or area < 0.55:
                continue
            selected |= members
            wall_planes.append(
                {
                    "axis_degrees": float(math.degrees(theta)),
                    "offset_m": float(offset),
                    "area_m2": float(area),
                    "height_span_m": float(height_span),
                    "length_span_m": float(length_span),
                }
            )
    return StructuralTrace(
        selected=selected,
        floor_z=floor_z,
        ceiling_z=ceiling_z,
        axis_degrees=float(math.degrees(base)),
        wall_planes=wall_planes,
    )


def _face_ranges(selected: np.ndarray) -> list[list[int]]:
    indices = np.flatnonzero(selected)
    if len(indices) == 0:
        return []
    ranges: list[list[int]] = []
    start = prior = int(indices[0])
    for value in map(int, indices[1:]):
        if value != prior + 1:
            ranges.append([start, prior])
            start = value
        prior = value
    ranges.append([start, prior])
    return ranges


def _mesh_from_faces(
    source: trimesh.Trimesh,
    selected: np.ndarray,
    *,
    local_origin: np.ndarray,
) -> trimesh.Trimesh:
    traced = source.submesh([np.flatnonzero(selected)], append=True, repair=False)
    if len(traced.faces) == 0:
        raise ValueError("trace contains no meaningful connected surface")
    traced.apply_translation(-local_origin)
    traced.visual = trimesh.visual.ColorVisuals(traced, face_colors=[150, 174, 192, 210])
    return traced


def _slug(value: str) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-")
    return normalized or "entity"


def _entity_selection(
    mesh: trimesh.Trimesh,
    *,
    position: np.ndarray,
    dimensions: np.ndarray,
    floor_z: float,
    ceiling_z: float,
) -> np.ndarray:
    centers = mesh.triangles_center
    relative = centers - position
    inside = np.all(np.abs(relative) <= dimensions * 0.56, axis=1)
    normals = mesh.face_normals
    structural_horizontal = (np.abs(normals[:, 2]) > HORIZONTAL_NORMAL_Z) & (
        (np.abs(centers[:, 2] - floor_z) < 0.075) | (np.abs(centers[:, 2] - ceiling_z) < 0.09)
    )
    return inside & ~structural_horizontal


def _trace_entity(
    mesh: trimesh.Trimesh,
    structural: StructuralTrace,
    spec: dict[str, Any],
) -> tuple[trimesh.Trimesh, np.ndarray]:
    position = np.asarray(spec["position_m"], dtype=float)
    dimensions = np.asarray(spec["dimensions_m"], dtype=float)
    if position.shape != (3,) or dimensions.shape != (3,) or np.any(dimensions <= 0):
        raise ValueError(f"invalid position or dimensions for {spec.get('name', 'entity')}")
    if str(spec.get("entity_type", "")).lower() == "room":
        selected = structural.selected
        origin = np.zeros(3)
    else:
        selected = _entity_selection(
            mesh,
            position=position,
            dimensions=dimensions,
            floor_z=structural.floor_z,
            ceiling_z=structural.ceiling_z,
        )
        origin = position
    return (
        _mesh_from_faces(
            mesh,
            selected,
            local_origin=origin,
        ),
        selected,
    )


def _write_review_image(
    mesh: trimesh.Trimesh,
    selections: list[tuple[str, np.ndarray]],
    destination: Path,
) -> None:
    centers = mesh.triangles_center
    combined = np.zeros(len(mesh.faces), dtype=bool)
    for _, selected in selections:
        combined |= selected
    figure, axes = plt.subplots(1, 3, figsize=(18, 6))
    projections = ((0, 1, "top"), (0, 2, "front"), (1, 2, "side"))
    for axis, (left, right, label) in zip(axes, projections, strict=True):
        axis.scatter(centers[:, left], centers[:, right], s=0.08, c="#d1d5db", alpha=0.12)
        axis.scatter(
            centers[combined, left],
            centers[combined, right],
            s=0.35,
            c=centers[combined, 2],
            cmap="viridis",
        )
        axis.set_title(f"{label}: traced surfaces over source")
        axis.set_aspect("equal")
        axis.grid(True, alpha=0.2)
    figure.tight_layout()
    figure.savefig(destination, dpi=180)


def trace_scan(
    *,
    source: Path,
    entities_path: Path,
    output_dir: Path,
    source_up: str,
) -> dict[str, Any]:
    mesh = _load_mesh(source, source_up=source_up)
    specs = json.loads(entities_path.read_text())
    if not isinstance(specs, list) or not specs:
        raise ValueError("entities JSON must contain a non-empty array")
    output_dir.mkdir(parents=True, exist_ok=True)
    structural = _trace_structure(mesh)
    selections: list[tuple[str, np.ndarray]] = []
    entities: list[dict[str, Any]] = []
    for spec in specs:
        traced, selected = _trace_entity(mesh, structural, spec)
        filename = f"{_slug(str(spec['name']))}.glb"
        traced.export(output_dir / filename)
        selections.append((str(spec["name"]), selected))
        entities.append(
            {
                "entity_id": spec.get("entity_id"),
                "name": spec["name"],
                "entity_type": spec.get("entity_type"),
                "geometry_path": filename,
                "position_m": spec["position_m"],
                "orientation_degrees": spec.get("orientation_degrees", [0.0, 0.0, 0.0]),
                "selected_source_faces": int(selected.sum()),
                "selected_face_ranges": _face_ranges(selected),
                "trace_bounds_m": traced.bounds.tolist(),
                "trace_area_m2": float(traced.area),
            }
        )
    manifest = {
        "source_file": source.name,
        "source_faces_total": int(len(mesh.faces)),
        "source_bounds_m": mesh.bounds.tolist(),
        "source_up": source_up,
        "floor_z_m": structural.floor_z,
        "ceiling_z_m": structural.ceiling_z,
        "manhattan_axis_degrees": structural.axis_degrees,
        "wall_planes": structural.wall_planes,
        "entities": entities,
    }
    manifest["source_views"] = render_source_views(
        mesh,
        output_dir=output_dir,
        target=np.array([0.0, 0.0, structural.floor_z + 1.15]),
    )
    (output_dir / "trace-manifest.json").write_text(json.dumps(manifest, indent=2))
    _write_review_image(mesh, selections, output_dir / "trace-review.png")
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path)
    parser.add_argument("--entities", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--source-up", choices=("y", "z"), default="y")
    args = parser.parse_args()
    manifest = trace_scan(
        source=args.source,
        entities_path=args.entities,
        output_dir=args.output,
        source_up=args.source_up,
    )
    print(
        json.dumps(
            {
                "output": str(args.output),
                "entities": len(manifest["entities"]),
                "source_faces": manifest["source_faces_total"],
                "wall_planes": len(manifest["wall_planes"]),
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
