"""Deterministic metric geometry extracted from self-contained GLB scenes."""

from __future__ import annotations

import json
import math
import struct
from dataclasses import dataclass
from typing import Any

import numpy as np

MAX_GLB_BYTES = 256 * 1024 * 1024
MAX_LOCAL_METRES = 1_000_000.0


@dataclass(frozen=True)
class GlbSceneGeometry:
    """Static scene vertices expressed in Lodge's local Z-up metre basis."""

    points: np.ndarray
    vertex_count: int
    triangle_count: int
    mesh_count: int
    material_count: int
    texture_count: int
    generator: str | None


@dataclass(frozen=True)
class LocalBounds:
    center_m: tuple[float, float, float]
    dimensions_m: tuple[float, float, float]


@dataclass(frozen=True)
class GlbNodeFrame:
    """One addressable GLB node frame in Lodge's local metric basis."""

    node_path: tuple[str, ...]
    position_m: tuple[float, float, float]
    orientation_quaternion: tuple[float, float, float, float]


_GLTF_TO_LODGE = np.array(
    [
        [1.0, 0.0, 0.0, 0.0],
        [0.0, 0.0, -1.0, 0.0],
        [0.0, 1.0, 0.0, 0.0],
        [0.0, 0.0, 0.0, 1.0],
    ],
    dtype=np.float64,
)


def parse_glb_scene_geometry(payload: bytes) -> GlbSceneGeometry:
    """Resolve static scene vertices and convert glTF Y-up into Lodge Z-up."""

    document, binary = _glb_chunks(payload)
    nodes = document.get("nodes", [])
    meshes = document.get("meshes", [])
    scenes = document.get("scenes", [])
    scene_index = document.get("scene", 0)
    if (
        not isinstance(nodes, list)
        or not isinstance(meshes, list)
        or not isinstance(scenes, list)
        or isinstance(scene_index, bool)
        or not isinstance(scene_index, int)
        or not 0 <= scene_index < len(scenes)
        or not isinstance(scenes[scene_index], dict)
    ):
        raise ValueError("GLB has no valid active scene")
    points: list[np.ndarray] = []
    vertex_count = 0
    triangle_count = 0
    visiting: set[int] = set()

    # Three.js applies the same +90 degree X rotation to every governed GLB.
    # Applying it here keeps server-side measurements in the rendered Z-up basis.
    def visit(node_id: int, parent: np.ndarray) -> None:
        nonlocal vertex_count, triangle_count
        if node_id in visiting:
            raise ValueError("GLB node hierarchy contains a cycle")
        if not 0 <= node_id < len(nodes) or not isinstance(nodes[node_id], dict):
            raise ValueError("GLB scene references an invalid node")
        visiting.add(node_id)
        node = nodes[node_id]
        world = parent @ _node_matrix(node)
        mesh_id = node.get("mesh")
        if mesh_id is not None:
            if (
                isinstance(mesh_id, bool)
                or not isinstance(mesh_id, int)
                or not 0 <= mesh_id < len(meshes)
            ):
                raise ValueError("GLB node references an invalid mesh")
            mesh = meshes[mesh_id]
            if not isinstance(mesh, dict):
                raise ValueError("GLB mesh is invalid")
            for primitive in mesh.get("primitives", []):
                if not isinstance(primitive, dict):
                    raise ValueError("GLB mesh primitive is invalid")
                position_id = primitive.get("attributes", {}).get("POSITION")
                if position_id is None:
                    continue
                local = _accessor_points(document, binary, int(position_id)).astype(np.float64)
                homogeneous = np.column_stack((local, np.ones(len(local))))
                points.append((homogeneous @ world.T)[:, :3])
                vertex_count += len(local)
                if "indices" in primitive:
                    triangle_count += int(document["accessors"][primitive["indices"]]["count"]) // 3
                else:
                    triangle_count += len(local) // 3
        children = node.get("children", [])
        if not isinstance(children, list):
            raise ValueError("GLB node children are invalid")
        for child in children:
            if isinstance(child, bool) or not isinstance(child, int):
                raise ValueError("GLB node references an invalid child")
            visit(child, world)
        visiting.remove(node_id)

    roots = scenes[scene_index].get("nodes", [])
    if not isinstance(roots, list):
        raise ValueError("GLB scene roots are invalid")
    for root in roots:
        if isinstance(root, bool) or not isinstance(root, int):
            raise ValueError("GLB scene references an invalid root")
        visit(root, _GLTF_TO_LODGE)
    if not points:
        raise ValueError("GLB contains no inspectable position geometry")
    return GlbSceneGeometry(
        points=np.concatenate(points),
        vertex_count=vertex_count,
        triangle_count=triangle_count,
        mesh_count=len(meshes),
        material_count=len(document.get("materials", [])),
        texture_count=len(document.get("textures", [])),
        generator=document.get("asset", {}).get("generator"),
    )


def glb_node_frames(
    payload: bytes,
    *,
    node_paths: list[list[str]],
) -> dict[tuple[str, ...], GlbNodeFrame]:
    """Resolve addressable named nodes to rigid metric frames.

    ``node_paths`` must come from the archive validator, which excludes
    ambiguous nodes. Singular, reflected, or sheared transforms fail closed;
    those transforms can render but cannot support a trustworthy part frame.
    """

    requested = {tuple(path) for path in node_paths}
    if not requested:
        return {}
    prefixes = {
        path[:depth]
        for path in requested
        for depth in range(1, len(path) + 1)
    }
    document, _binary = _glb_chunks(payload)
    nodes = document.get("nodes", [])
    scenes = document.get("scenes", [])
    scene_index = document.get("scene", 0)
    if (
        not isinstance(nodes, list)
        or not isinstance(scenes, list)
        or isinstance(scene_index, bool)
        or not isinstance(scene_index, int)
        or not 0 <= scene_index < len(scenes)
        or not isinstance(scenes[scene_index], dict)
    ):
        raise ValueError("GLB has no valid active scene")
    frames: dict[tuple[str, ...], GlbNodeFrame] = {}
    visiting: set[int] = set()

    def visit(node_id: int, parent: np.ndarray, parent_path: tuple[str, ...]) -> None:
        if node_id in visiting:
            raise ValueError("GLB node hierarchy contains a cycle")
        if not 0 <= node_id < len(nodes) or not isinstance(nodes[node_id], dict):
            raise ValueError("GLB scene references an invalid node")
        node = nodes[node_id]
        raw_name = node.get("name", f"node_{node_id}")
        if not isinstance(raw_name, str):
            return
        path = (*parent_path, raw_name)
        if path not in prefixes:
            return
        visiting.add(node_id)
        world = parent @ _node_matrix(node)
        if path in requested:
            frames[path] = _rigid_node_frame(path, world)
        children = node.get("children", [])
        if not isinstance(children, list):
            raise ValueError("GLB node children are invalid")
        for child in children:
            if isinstance(child, bool) or not isinstance(child, int):
                raise ValueError("GLB node references an invalid child")
            visit(child, world, path)
        visiting.remove(node_id)

    roots = scenes[scene_index].get("nodes", [])
    if not isinstance(roots, list):
        raise ValueError("GLB scene roots are invalid")
    for root in roots:
        if isinstance(root, bool) or not isinstance(root, int):
            raise ValueError("GLB scene references an invalid root")
        visit(root, _GLTF_TO_LODGE, ())
    missing = requested - frames.keys()
    if missing:
        raise ValueError(
            "GLB node frames are unavailable: "
            + ", ".join("/".join(path) for path in sorted(missing)[:8])
        )
    return frames


def _rigid_node_frame(path: tuple[str, ...], world: np.ndarray) -> GlbNodeFrame:
    position = world[:3, 3]
    basis = world[:3, :3]
    scales = np.linalg.norm(basis, axis=0)
    if (
        not np.isfinite(position).all()
        or not np.isfinite(basis).all()
        or np.any(scales <= 1e-12)
        or np.any(np.abs(position) > MAX_LOCAL_METRES)
    ):
        raise ValueError(f"GLB node frame {'/'.join(path)} is outside metric bounds")
    rotation = basis / scales
    if not np.allclose(rotation.T @ rotation, np.eye(3), atol=1e-7, rtol=0.0):
        raise ValueError(f"GLB node frame {'/'.join(path)} contains shear")
    determinant = float(np.linalg.det(rotation))
    if not math.isclose(determinant, 1.0, abs_tol=1e-7):
        raise ValueError(f"GLB node frame {'/'.join(path)} is reflected or singular")
    return GlbNodeFrame(
        node_path=path,
        position_m=tuple(float(value) for value in position),  # type: ignore[arg-type]
        orientation_quaternion=_rotation_quaternion(rotation),
    )


def _rotation_quaternion(rotation: np.ndarray) -> tuple[float, float, float, float]:
    """Convert a proper 3x3 rotation matrix to a canonical quaternion."""

    trace = float(np.trace(rotation))
    if trace > 0:
        scale = math.sqrt(trace + 1.0) * 2
        quaternion = (
            (rotation[2, 1] - rotation[1, 2]) / scale,
            (rotation[0, 2] - rotation[2, 0]) / scale,
            (rotation[1, 0] - rotation[0, 1]) / scale,
            0.25 * scale,
        )
    else:
        axis = int(np.argmax(np.diag(rotation)))
        if axis == 0:
            scale = math.sqrt(1.0 + rotation[0, 0] - rotation[1, 1] - rotation[2, 2]) * 2
            quaternion = (
                0.25 * scale,
                (rotation[0, 1] + rotation[1, 0]) / scale,
                (rotation[0, 2] + rotation[2, 0]) / scale,
                (rotation[2, 1] - rotation[1, 2]) / scale,
            )
        elif axis == 1:
            scale = math.sqrt(1.0 + rotation[1, 1] - rotation[0, 0] - rotation[2, 2]) * 2
            quaternion = (
                (rotation[0, 1] + rotation[1, 0]) / scale,
                0.25 * scale,
                (rotation[1, 2] + rotation[2, 1]) / scale,
                (rotation[0, 2] - rotation[2, 0]) / scale,
            )
        else:
            scale = math.sqrt(1.0 + rotation[2, 2] - rotation[0, 0] - rotation[1, 1]) * 2
            quaternion = (
                (rotation[0, 2] + rotation[2, 0]) / scale,
                (rotation[1, 2] + rotation[2, 1]) / scale,
                0.25 * scale,
                (rotation[1, 0] - rotation[0, 1]) / scale,
            )
    length = math.sqrt(sum(float(value) ** 2 for value in quaternion))
    normalized = tuple(float(value) / length for value in quaternion)
    if normalized[3] < 0:
        normalized = tuple(-value for value in normalized)
    return normalized  # type: ignore[return-value]


def local_bounds(geometry: GlbSceneGeometry) -> LocalBounds | None:
    """Return a conservative local AABB, or none for a degenerate scene."""

    minimum = geometry.points.min(axis=0)
    maximum = geometry.points.max(axis=0)
    dimensions = maximum - minimum
    if not np.isfinite(minimum).all() or not np.isfinite(maximum).all():
        raise ValueError("GLB geometry contains non-finite coordinates")
    if any(
        not math.isfinite(float(value)) or value <= 1e-9 or value > MAX_LOCAL_METRES
        for value in dimensions
    ):
        return None
    center = (minimum + maximum) / 2.0
    if any(abs(float(value)) > MAX_LOCAL_METRES for value in center):
        return None
    return LocalBounds(
        center_m=(float(center[0]), float(center[1]), float(center[2])),
        dimensions_m=(
            float(dimensions[0]),
            float(dimensions[1]),
            float(dimensions[2]),
        ),
    )


def _glb_chunks(payload: bytes) -> tuple[dict[str, Any], bytes]:
    if len(payload) < 20 or len(payload) > MAX_GLB_BYTES:
        raise ValueError("GLB size is invalid or exceeds the 256 MB geometry limit")
    magic, version, total = struct.unpack_from("<4sII", payload)
    if magic != b"glTF" or version != 2 or total != len(payload):
        raise ValueError("source is not a complete glTF 2.0 binary")
    offset = 12
    document: dict[str, Any] | None = None
    binary = b""
    while offset + 8 <= len(payload):
        length, kind = struct.unpack_from("<I4s", payload, offset)
        offset += 8
        chunk = payload[offset : offset + length]
        offset += length
        if kind == b"JSON":
            document = json.loads(chunk)
        elif kind == b"BIN\x00":
            binary = chunk
    if document is None:
        raise ValueError("GLB has no JSON document")
    return document, binary


def _node_matrix(node: dict[str, Any]) -> np.ndarray:
    if "matrix" in node:
        values = node["matrix"]
        if not isinstance(values, list) or len(values) != 16:
            raise ValueError("GLB node matrix is invalid")
        result = np.asarray(values, dtype=np.float64).reshape((4, 4), order="F")
        if not np.isfinite(result).all() or not np.allclose(
            result[3], [0.0, 0.0, 0.0, 1.0], atol=1e-12, rtol=0.0
        ):
            raise ValueError("GLB node matrix must be a finite affine transform")
        return result
    translation = np.asarray(node.get("translation", [0, 0, 0]), dtype=np.float64)
    scale = np.asarray(node.get("scale", [1, 1, 1]), dtype=np.float64)
    rotation = node.get("rotation", [0, 0, 0, 1])
    if translation.shape != (3,) or scale.shape != (3,) or len(rotation) != 4:
        raise ValueError("GLB node transform is invalid")
    x, y, z, w = (float(value) for value in rotation)
    rotate = np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ]
    )
    result = np.eye(4)
    result[:3, :3] = rotate @ np.diag(scale)
    result[:3, 3] = translation
    if not np.isfinite(result).all():
        raise ValueError("GLB node transform contains non-finite values")
    return result


def _accessor_points(document: dict[str, Any], binary: bytes, accessor_id: int) -> np.ndarray:
    accessors = document.get("accessors", [])
    views = document.get("bufferViews", [])
    if not 0 <= accessor_id < len(accessors) or not isinstance(accessors[accessor_id], dict):
        raise ValueError("GLB position accessor is invalid")
    accessor = accessors[accessor_id]
    if accessor.get("type") != "VEC3" or accessor.get("componentType") != 5126:
        raise ValueError("GLB positions must use float32 VEC3 accessors")
    view_id = accessor.get("bufferView")
    if isinstance(view_id, bool) or not isinstance(view_id, int) or not 0 <= view_id < len(views):
        raise ValueError("GLB position buffer view is invalid")
    view = views[view_id]
    start = int(view.get("byteOffset", 0)) + int(accessor.get("byteOffset", 0))
    count = int(accessor["count"])
    stride = int(view.get("byteStride", 12))
    end = start + max(0, count - 1) * stride + 12
    if count <= 0 or stride < 12 or end > len(binary):
        raise ValueError("position accessor exceeds the GLB binary chunk")
    if stride == 12:
        return np.frombuffer(binary, dtype="<f4", count=count * 3, offset=start).reshape((-1, 3))
    return np.stack(
        [
            np.frombuffer(binary, dtype="<f4", count=3, offset=start + index * stride)
            for index in range(count)
        ]
    )


__all__ = [
    "GlbNodeFrame",
    "GlbSceneGeometry",
    "LocalBounds",
    "glb_node_frames",
    "local_bounds",
    "parse_glb_scene_geometry",
]
