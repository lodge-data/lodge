"""Small self-contained GLB geometry reader for benchmark scoring."""

from __future__ import annotations

import json
import math
import struct
from pathlib import Path
from typing import Any

import numpy as np

_COMPONENT_DTYPES = {
    5120: np.dtype("<i1"),
    5121: np.dtype("<u1"),
    5122: np.dtype("<i2"),
    5123: np.dtype("<u2"),
    5125: np.dtype("<u4"),
    5126: np.dtype("<f4"),
}
_TYPE_COMPONENTS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


def _chunks(payload: bytes) -> tuple[dict[str, Any], bytes]:
    if len(payload) < 20 or payload[:4] != b"glTF":
        raise ValueError("geometry must be binary glTF")
    version, declared = struct.unpack_from("<II", payload, 4)
    if version != 2 or declared != len(payload):
        raise ValueError("geometry must be valid glTF 2.0 binary")
    offset = 12
    document: dict[str, Any] | None = None
    binary = b""
    while offset < len(payload):
        if offset + 8 > len(payload):
            raise ValueError("GLB contains a truncated chunk header")
        length, kind = struct.unpack_from("<I4s", payload, offset)
        offset += 8
        if offset + length > len(payload):
            raise ValueError("GLB contains a truncated chunk")
        data = payload[offset : offset + length]
        offset += length
        if kind == b"JSON":
            document = json.loads(data.rstrip(b" \x00"))
        elif kind == b"BIN\x00":
            binary = data
    if not isinstance(document, dict) or not binary:
        raise ValueError("GLB must contain JSON and binary chunks")
    if document.get("buffers", [{}])[0].get("uri"):
        raise ValueError("GLB geometry must be self-contained")
    return document, binary


def _accessor(document: dict[str, Any], binary: bytes, index: int) -> np.ndarray:
    accessor = document["accessors"][index]
    if accessor.get("sparse"):
        raise ValueError("sparse GLB accessors are unsupported")
    view = document["bufferViews"][accessor["bufferView"]]
    if view.get("buffer", 0) != 0:
        raise ValueError("GLB geometry must use one embedded buffer")
    dtype = _COMPONENT_DTYPES.get(accessor.get("componentType"))
    components = _TYPE_COMPONENTS.get(accessor.get("type"))
    if dtype is None or components is None:
        raise ValueError("GLB accessor has an unsupported component layout")
    count = int(accessor.get("count", 0))
    if count <= 0:
        raise ValueError("GLB accessor must not be empty")
    stride = int(view.get("byteStride", dtype.itemsize * components))
    start = int(view.get("byteOffset", 0)) + int(accessor.get("byteOffset", 0))
    end = start + (count - 1) * stride + dtype.itemsize * components
    if start < 0 or end > len(binary):
        raise ValueError("GLB accessor escapes its binary chunk")
    return np.ndarray(
        shape=(count, components),
        dtype=dtype,
        buffer=binary,
        offset=start,
        strides=(stride, dtype.itemsize),
    ).copy()


def _quaternion_matrix(value: list[float]) -> np.ndarray:
    x, y, z, w = (float(component) for component in value)
    norm = math.sqrt(x * x + y * y + z * z + w * w)
    if not math.isfinite(norm) or norm < 1e-12:
        raise ValueError("GLB node quaternion is invalid")
    x, y, z, w = x / norm, y / norm, z / norm, w / norm
    return np.array(
        [
            [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
            [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
            [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
        ],
        dtype=np.float64,
    )


def transform_matrix(transform: dict[str, Any]) -> np.ndarray:
    if "matrix" in transform:
        values = transform["matrix"]
        if not isinstance(values, list) or len(values) != 16:
            raise ValueError("GLB node matrix must have 16 values")
        return np.asarray(values, dtype=np.float64).reshape((4, 4), order="F")
    matrix = np.eye(4, dtype=np.float64)
    translation = transform.get("translation", [0.0, 0.0, 0.0])
    scale = transform.get("scale", [1.0, 1.0, 1.0])
    rotation = transform.get("rotation", [0.0, 0.0, 0.0, 1.0])
    if not all(isinstance(value, list) for value in (translation, scale, rotation)):
        raise ValueError("GLB node transform is malformed")
    matrix[:3, :3] = _quaternion_matrix(rotation) @ np.diag(np.asarray(scale, dtype=float))
    matrix[:3, 3] = np.asarray(translation, dtype=float)
    if not np.isfinite(matrix).all():
        raise ValueError("GLB node transform must be finite")
    return matrix


def load_glb_vertices(path: Path) -> np.ndarray:
    document, binary = _chunks(path.read_bytes())
    meshes = document.get("meshes", [])
    nodes = document.get("nodes", [])
    scenes = document.get("scenes", [])
    scene_index = int(document.get("scene", 0))
    if not isinstance(meshes, list) or not isinstance(nodes, list) or not scenes:
        raise ValueError("GLB contains no scene geometry")
    roots = scenes[scene_index].get("nodes", [])
    collected: list[np.ndarray] = []

    def visit(node_index: int, parent: np.ndarray, ancestors: frozenset[int]) -> None:
        if node_index in ancestors:
            raise ValueError("GLB node hierarchy contains a cycle")
        node = nodes[node_index]
        world = parent @ transform_matrix(node)
        mesh_index = node.get("mesh")
        if mesh_index is not None:
            for primitive in meshes[int(mesh_index)].get("primitives", []):
                position_index = primitive.get("attributes", {}).get("POSITION")
                if position_index is None:
                    continue
                vertices = _accessor(document, binary, int(position_index))
                if vertices.shape[1] != 3:
                    raise ValueError("GLB POSITION accessor must be VEC3")
                homogeneous = np.column_stack((vertices.astype(np.float64), np.ones(len(vertices))))
                collected.append((world @ homogeneous.T).T[:, :3])
        next_ancestors = ancestors | {node_index}
        for child in node.get("children", []):
            visit(int(child), world, next_ancestors)

    for root in roots:
        visit(int(root), np.eye(4, dtype=np.float64), frozenset())
    if not collected:
        raise ValueError("GLB contains no POSITION geometry")
    vertices = np.concatenate(collected)
    if not np.isfinite(vertices).all():
        raise ValueError("GLB contains non-finite vertices")
    return vertices


__all__ = ["load_glb_vertices", "transform_matrix"]
