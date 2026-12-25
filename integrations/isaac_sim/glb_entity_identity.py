"""Discover and annotate independently selectable objects in a GLB scene."""

from __future__ import annotations

import json
import math
import struct
from dataclasses import dataclass
from typing import Any, Mapping


@dataclass(frozen=True)
class GlbEntityNode:
    node_index: int
    name: str
    mesh_count: int


def validate_relative_usd_asset_path(value: str) -> str:
    segments = value.split("/")
    if value.startswith("/") or ".." in segments or not value.endswith((".usd", ".usda", ".usdc")):
        raise ValueError("environment path must be a bounded relative USD asset path")
    return value


def read_glb_document(payload: bytes) -> tuple[dict[str, Any], bytes]:
    if len(payload) < 20:
        raise ValueError("GLB is incomplete")
    magic, version, total = struct.unpack_from("<4sII", payload)
    if magic != b"glTF" or version != 2 or total != len(payload):
        raise ValueError("source must be a complete glTF 2.0 binary")
    json_length, json_kind = struct.unpack_from("<I4s", payload, 12)
    if json_kind != b"JSON" or 20 + json_length > len(payload):
        raise ValueError("GLB has no complete leading JSON chunk")
    document = json.loads(payload[20 : 20 + json_length])
    if not isinstance(document, dict):
        raise ValueError("GLB JSON chunk must contain an object")
    return document, payload[20 + json_length :]


def write_glb_document(document: dict[str, Any], remainder: bytes) -> bytes:
    encoded = json.dumps(document, separators=(",", ":")).encode()
    encoded += b" " * (-len(encoded) % 4)
    return (
        struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(encoded) + len(remainder))
        + struct.pack("<I4s", len(encoded), b"JSON")
        + encoded
        + remainder
    )


def _mesh_count(nodes: list[dict[str, Any]], start: int) -> int:
    stack = [start]
    visited: set[int] = set()
    meshes = 0
    while stack:
        index = stack.pop()
        if index in visited or index < 0 or index >= len(nodes):
            continue
        visited.add(index)
        node = nodes[index]
        meshes += int("mesh" in node)
        stack.extend(int(child) for child in node.get("children", []))
    return meshes


def discover_entity_nodes(document: dict[str, Any]) -> list[GlbEntityNode]:
    nodes = document.get("nodes")
    scenes = document.get("scenes")
    if not isinstance(nodes, list) or not isinstance(scenes, list) or not scenes:
        raise ValueError("GLB scene graph is missing")
    scene_index = int(document.get("scene", 0))
    if scene_index < 0 or scene_index >= len(scenes):
        raise ValueError("GLB default scene is invalid")
    roots = [int(index) for index in scenes[scene_index].get("nodes", [])]
    if not roots:
        raise ValueError("GLB default scene has no nodes")

    candidates = roots
    while len(candidates) == 1:
        node = nodes[candidates[0]]
        children = [int(index) for index in node.get("children", [])]
        if "mesh" in node or len(children) != 1:
            if "mesh" not in node and children:
                candidates = children
            break
        candidates = children
    if len(candidates) == 1:
        children = [int(index) for index in nodes[candidates[0]].get("children", [])]
        if "mesh" not in nodes[candidates[0]] and children:
            candidates = children

    result = []
    for index in candidates:
        if index < 0 or index >= len(nodes):
            raise ValueError("GLB scene references an invalid node")
        count = _mesh_count(nodes, index)
        if count == 0:
            continue
        raw_name = nodes[index].get("name")
        name = raw_name.strip() if isinstance(raw_name, str) else ""
        result.append(
            GlbEntityNode(
                node_index=index,
                name=name or f"Scene object {index + 1}",
                mesh_count=count,
            )
        )
    if not result:
        raise ValueError("GLB scene has no independently selectable mesh roots")
    if len(result) > 10_000:
        raise ValueError("GLB scene has more than 10,000 independently selectable roots")
    return result


def embed_entity_ids(payload: bytes, entity_ids: Mapping[int, str]) -> bytes:
    document, remainder = read_glb_document(payload)
    nodes = document.get("nodes")
    if not isinstance(nodes, list):
        raise ValueError("GLB scene graph is missing")
    for index, entity_id in entity_ids.items():
        if index < 0 or index >= len(nodes) or not entity_id.strip():
            raise ValueError("entity identity mapping is invalid")
        extras = nodes[index].get("extras")
        if extras is None:
            extras = {}
        if not isinstance(extras, dict):
            raise ValueError("GLB node extras must be an object")
        nodes[index]["extras"] = {**extras, "lodgeEntityId": entity_id}
    return write_glb_document(document, remainder)


def translate_scene_roots(
    payload: bytes,
    translation: tuple[float, float, float],
) -> bytes:
    """Translate a GLB in its standard glTF coordinate system."""

    if len(translation) != 3 or not all(
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
        for value in translation
    ):
        raise ValueError("GLB root translation must contain three finite numeric values")
    document, remainder = read_glb_document(payload)
    scenes = document.get("scenes")
    nodes = document.get("nodes")
    if not isinstance(scenes, list) or not scenes or not isinstance(nodes, list):
        raise ValueError("GLB scene graph is missing")
    scene_index = int(document.get("scene", 0))
    if scene_index < 0 or scene_index >= len(scenes):
        raise ValueError("GLB default scene is invalid")
    roots = scenes[scene_index].get("nodes", [])
    if not isinstance(roots, list) or not roots:
        raise ValueError("GLB default scene has no nodes")
    for raw_index in roots:
        index = int(raw_index)
        if index < 0 or index >= len(nodes):
            raise ValueError("GLB scene references an invalid node")
        node = nodes[index]
        current = node.get("translation", [0.0, 0.0, 0.0])
        if not isinstance(current, list) or len(current) != 3:
            raise ValueError("GLB root translation is invalid")
        node["translation"] = [
            float(current[axis]) + float(translation[axis]) for axis in range(3)
        ]
    return write_glb_document(document, remainder)
