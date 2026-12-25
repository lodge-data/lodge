"""Serialize explicit spatial CAD parts as entity-owned GLB geometry."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import trimesh
from spatial_cad import Part, build_entity_parts


def _mesh(part: Part, tolerance: float) -> trimesh.Trimesh:
    vertices, triangles = part.shape.tessellate(tolerance, 0.12)
    # CadQuery and Lodge use Z-up; glTF assets are Y-up by specification.
    # Serialize the equivalent right-handed basis so every compliant loader
    # reconstructs the same Lodge metric pose: (x, y, z) -> (x, z, -y).
    mesh = trimesh.Trimesh(
        vertices=np.asarray([[vertex.x, vertex.z, -vertex.y] for vertex in vertices]),
        faces=np.asarray(triangles),
        process=False,
    )
    mesh.visual = trimesh.visual.ColorVisuals(mesh, face_colors=part.color)
    return mesh


def export_entity(spec: dict[str, Any], destination: Path) -> dict[str, Any]:
    parts = build_entity_parts(spec)
    scene = trimesh.Scene()
    for index, part in enumerate(parts):
        scene.add_geometry(_mesh(part, 0.006), node_name=f"{index:03d}-{part.name}")
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(scene.export(file_type="glb"))
    gltf_bounds = scene.bounds
    bounds = np.asarray(
        [
            [gltf_bounds[0][0], -gltf_bounds[1][2], gltf_bounds[0][1]],
            [gltf_bounds[1][0], -gltf_bounds[0][2], gltf_bounds[1][1]],
        ]
    )
    return {
        "parts": len(parts),
        "triangles": int(sum(len(geometry.faces) for geometry in scene.geometry.values())),
        "bounds_m": bounds.tolist(),
        "size_m": (bounds[1] - bounds[0]).tolist(),
        "volume_m3": float(sum(abs(mesh.volume) for mesh in scene.geometry.values())),
    }
