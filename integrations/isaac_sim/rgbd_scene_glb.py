#!/usr/bin/env python3
"""Fuse calibrated RGB and radial-depth captures into an observed GLB surface."""

from __future__ import annotations

import argparse
import json
import math
import struct
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image


def _camera_basis(position: np.ndarray, look_at: np.ndarray) -> tuple[np.ndarray, ...]:
    forward = look_at - position
    forward /= np.linalg.norm(forward)
    right = np.cross(forward, np.array([0.0, 0.0, 1.0]))
    right_norm = np.linalg.norm(right)
    if right_norm < 1e-9:
        raise ValueError("camera view direction cannot be parallel to world up")
    right /= right_norm
    up = np.cross(right, forward)
    up /= np.linalg.norm(up)
    return right, up, forward


def backproject_capture(
    *,
    capture: dict[str, Any],
    depth: np.ndarray,
    rgb: np.ndarray,
    stride: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    intrinsics = capture.get("intrinsics")
    if not isinstance(intrinsics, dict):
        raise ValueError("capture is missing camera intrinsics")
    height, width = depth.shape
    if rgb.shape[:2] != (height, width) or rgb.shape[2] < 3:
        raise ValueError("RGB and depth resolutions do not match")
    expected = intrinsics.get("resolution_px")
    if expected != [width, height]:
        raise ValueError("capture resolution does not match its calibration")
    fx = float(intrinsics["fx_px"])
    fy = float(intrinsics["fy_px"])
    cx = float(intrinsics["cx_px"])
    cy = float(intrinsics["cy_px"])
    position = np.asarray(capture["position_m"], dtype=np.float64)
    look_at = np.asarray(capture["look_at_m"], dtype=np.float64)
    if position.shape != (3,) or look_at.shape != (3,):
        raise ValueError("capture extrinsics must contain three-dimensional vectors")
    right, up, forward = _camera_basis(position, look_at)

    rows = np.arange(0, height, stride)
    columns = np.arange(0, width, stride)
    sampled_depth = depth[np.ix_(rows, columns)].astype(np.float64)
    grid_x, grid_y = np.meshgrid(columns, rows)
    horizontal = (grid_x - cx) / fx
    vertical = -(grid_y - cy) / fy
    rays = (
        forward[None, None, :]
        + horizontal[:, :, None] * right[None, None, :]
        + vertical[:, :, None] * up[None, None, :]
    )
    rays /= np.linalg.norm(rays, axis=2, keepdims=True)
    points = position[None, None, :] + rays * sampled_depth[:, :, None]
    clipping = intrinsics.get("clipping_range_m", [0.05, 100.0])
    valid = (
        np.isfinite(sampled_depth)
        & (sampled_depth >= float(clipping[0]))
        & (sampled_depth <= float(clipping[1]))
        & np.isfinite(points).all(axis=2)
    )
    colors = rgb[np.ix_(rows, columns)][:, :, :3].astype(np.float32) / 255.0
    return points.astype(np.float32), colors, valid


def _capture_mesh(
    points: np.ndarray,
    colors: np.ndarray,
    valid: np.ndarray,
    *,
    maximum_edge_m: float,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    height, width = valid.shape
    index_grid = np.full((height, width), -1, dtype=np.int64)
    index_grid[valid] = np.arange(int(valid.sum()))
    vertices = points[valid]
    vertex_colors = colors[valid]
    triangles: list[np.ndarray] = []
    for offsets in (((0, 0), (1, 0), (0, 1)), ((1, 0), (1, 1), (0, 1))):
        masks = [valid[dy : height - 1 + dy, dx : width - 1 + dx] for dx, dy in offsets]
        mask = masks[0] & masks[1] & masks[2]
        if not mask.any():
            continue
        grid_indices = [index_grid[dy : height - 1 + dy, dx : width - 1 + dx] for dx, dy in offsets]
        candidate = np.stack([item[mask] for item in grid_indices], axis=1)
        triangle_points = vertices[candidate]
        edges = np.stack(
            (
                np.linalg.norm(triangle_points[:, 0] - triangle_points[:, 1], axis=1),
                np.linalg.norm(triangle_points[:, 1] - triangle_points[:, 2], axis=1),
                np.linalg.norm(triangle_points[:, 2] - triangle_points[:, 0], axis=1),
            ),
            axis=1,
        )
        triangles.append(candidate[(edges <= maximum_edge_m).all(axis=1)].astype(np.uint32))
    indices = np.concatenate(triangles) if triangles else np.empty((0, 3), dtype=np.uint32)
    if len(vertices) < 3 or not len(indices):
        raise ValueError("capture produced no connected observed surface")
    return vertices, vertex_colors, indices


def _aligned(payload: bytes) -> bytes:
    return payload + b"\x00" * (-len(payload) % 4)


@dataclass(frozen=True)
class SceneMeshGroup:
    name: str
    meshes: list[tuple[np.ndarray, np.ndarray, np.ndarray]]
    entity_id: str | None = None


def write_scene_glb(
    output_path: Path,
    meshes: list[tuple[np.ndarray, np.ndarray, np.ndarray]],
) -> None:
    write_grouped_scene_glb(
        output_path,
        [SceneMeshGroup(name="Observed scene", meshes=meshes)],
    )


def write_grouped_scene_glb(
    output_path: Path,
    groups: list[SceneMeshGroup],
) -> None:
    if not groups or any(not group.meshes for group in groups):
        raise ValueError("GLB scene groups must be non-empty")
    binary = bytearray()
    buffer_views = []
    accessors = []
    mesh_documents = []
    nodes = []
    for group in groups:
        primitives = []
        for vertices, colors, indices in group.meshes:
            attributes: dict[str, int] = {}
            for semantic, values, component_type, accessor_type in (
                ("POSITION", vertices.astype("<f4"), 5126, "VEC3"),
                ("COLOR_0", colors.astype("<f4"), 5126, "VEC3"),
            ):
                offset = len(binary)
                payload = _aligned(values.tobytes())
                binary.extend(payload)
                view_index = len(buffer_views)
                buffer_views.append(
                    {"buffer": 0, "byteOffset": offset, "byteLength": values.nbytes}
                )
                accessor: dict[str, Any] = {
                    "bufferView": view_index,
                    "componentType": component_type,
                    "count": len(values),
                    "type": accessor_type,
                }
                if semantic == "POSITION":
                    accessor["min"] = values.min(axis=0).astype(float).tolist()
                    accessor["max"] = values.max(axis=0).astype(float).tolist()
                accessors.append(accessor)
                attributes[semantic] = len(accessors) - 1
            flattened = indices.reshape(-1).astype("<u4")
            offset = len(binary)
            binary.extend(_aligned(flattened.tobytes()))
            buffer_views.append({"buffer": 0, "byteOffset": offset, "byteLength": flattened.nbytes})
            accessors.append(
                {
                    "bufferView": len(buffer_views) - 1,
                    "componentType": 5125,
                    "count": len(flattened),
                    "type": "SCALAR",
                }
            )
            primitives.append({"attributes": attributes, "indices": len(accessors) - 1, "mode": 4})
        mesh_documents.append({"name": group.name, "primitives": primitives})
        node: dict[str, Any] = {"mesh": len(mesh_documents) - 1, "name": group.name}
        if group.entity_id:
            node["extras"] = {"lodgeEntityId": group.entity_id}
        nodes.append(node)
    document = {
        "asset": {"version": "2.0", "generator": "Lodge RGB-D observation fusion"},
        "scene": 0,
        "scenes": [{"nodes": list(range(len(nodes)))}],
        "nodes": nodes,
        "meshes": mesh_documents,
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": buffer_views,
        "accessors": accessors,
    }
    encoded = json.dumps(document, separators=(",", ":")).encode()
    encoded += b" " * (-len(encoded) % 4)
    total = 12 + 8 + len(encoded) + 8 + len(binary)
    output_path.write_bytes(
        b"glTF"
        + struct.pack("<II", 2, total)
        + struct.pack("<I4s", len(encoded), b"JSON")
        + encoded
        + struct.pack("<I4s", len(binary), b"BIN\x00")
        + binary
    )


def build_observed_scene(
    bundle_dir: Path,
    output_path: Path,
    *,
    stride: int = 8,
    maximum_edge_m: float = 0.15,
) -> dict[str, Any]:
    if stride < 1 or stride > 64:
        raise ValueError("stride must be between 1 and 64")
    if not math.isfinite(maximum_edge_m) or maximum_edge_m <= 0:
        raise ValueError("maximum edge must be positive and finite")
    packet = json.loads((bundle_dir / "sensor_packet.json").read_text(encoding="utf-8"))
    meshes = []
    captures = []
    for capture in packet.get("captures", []):
        depth = np.load(bundle_dir / capture["depth_path"], allow_pickle=False)
        rgb = np.asarray(Image.open(bundle_dir / capture["rgb_path"]).convert("RGB"))
        points, colors, valid = backproject_capture(
            capture=capture,
            depth=depth,
            rgb=rgb,
            stride=stride,
        )
        mesh = _capture_mesh(points, colors, valid, maximum_edge_m=maximum_edge_m)
        meshes.append(mesh)
        captures.append(
            {
                "camera_id": capture.get("camera_id"),
                "vertices": len(mesh[0]),
                "triangles": len(mesh[2]),
            }
        )
    if not meshes:
        raise ValueError("sensor packet has no captures")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    write_scene_glb(output_path, meshes)
    return {
        "output": str(output_path),
        "bytes": output_path.stat().st_size,
        "captures": captures,
        "vertices": sum(len(mesh[0]) for mesh in meshes),
        "triangles": sum(len(mesh[2]) for mesh in meshes),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--bundle-dir", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--stride", type=int, default=8)
    parser.add_argument("--maximum-edge-m", type=float, default=0.15)
    args = parser.parse_args()
    result = build_observed_scene(
        args.bundle_dir,
        args.output,
        stride=args.stride,
        maximum_edge_m=args.maximum_edge_m,
    )
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
