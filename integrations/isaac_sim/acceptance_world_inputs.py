"""Create self-contained governed world inputs for standalone Isaac acceptance."""

from __future__ import annotations

import hashlib
import io
import json
import struct
import tarfile
from pathlib import Path
from typing import Any

SOURCE_FILE_ID = "10000000-0000-4000-8000-000000000099"
ENVIRONMENT_ID = "20000000-0000-4000-8000-000000000005"
MESH_ENVIRONMENT_ID = "20000000-0000-4000-8000-000000000006"


def stage_acceptance_world_inputs(output_dir: Path, request: dict[str, Any]) -> None:
    """Write a canonical snapshot and matching asset bundle into one task directory."""

    provenance = request["world_snapshot"]
    root_id = request["root_frame"]["entity_id"]
    site_model_id = provenance["site_model_id"]
    source = _triangle_glb()
    source_hash = hashlib.sha256(source).hexdigest()
    role_entities = _unique_role_entities(request["roles"])
    snapshot = {
        "schema_version": 2,
        "captured_at": provenance["captured_at"],
        "captured_by": None,
        "label": "Isaac standalone acceptance world",
        "source_operation_run_id": request["operation_run_id"],
        "project_id": "10000000-0000-4000-8000-000000000098",
        "tenant_id": None,
        "project_branch_id": None,
        "site_model": {
            "id": site_model_id,
            "facility_entity_id": root_id,
            "name": request["root_frame"].get("name", "Isaac acceptance workcell"),
            "version": 1,
            "source_format": "glb",
            "manifest": {},
            "source_file": {
                "id": SOURCE_FILE_ID,
                "content_hash": source_hash,
                "content_type": "model/gltf-binary",
                "size_bytes": len(source),
            },
        },
        "entities": [
            _root_entity(root_id),
            *[_scene_entity(item, root_id) for item in role_entities],
            _environment_entity(root_id),
            _mesh_environment_entity(root_id, source_hash),
        ],
        "relationships": [],
    }
    snapshot_bytes = _canonical_json(snapshot)
    snapshot_hash = hashlib.sha256(snapshot_bytes).hexdigest()
    manifest = {
        "schema": "lodge.spatial-world-assets.v1",
        "world_snapshot_id": provenance["id"],
        "world_snapshot_hash": snapshot_hash,
        "site_model": {
            "id": site_model_id,
            "source_format": "glb",
            "path": "site_model/source.glb",
            "sha256": source_hash,
            "size_bytes": len(source),
            "content_type": "model/gltf-binary",
        },
        "entity_geometries": [
            {
                "entity_id": MESH_ENVIRONMENT_ID,
                "binding_id": MESH_ENVIRONMENT_ID,
                "path": "entity_geometry/acceptance.glb",
                "sha256": source_hash,
                "size_bytes": len(source),
            }
        ],
    }
    inputs_dir = output_dir / "inputs"
    inputs_dir.mkdir(mode=0o700)
    snapshot_path = inputs_dir / "world_snapshot.json"
    archive_path = inputs_dir / "world_assets.tar"
    snapshot_path.write_bytes(snapshot_bytes)
    with tarfile.open(archive_path, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        _add_file(archive, "manifest.json", _canonical_json(manifest))
        _add_file(archive, "site_model/source.glb", source)
        _add_file(archive, "entity_geometry/acceptance.glb", source)
    archive_bytes = archive_path.read_bytes()
    provenance["content_hash"] = snapshot_hash
    request["input_artifacts"] = [
        _declaration(
            "world_snapshot.json",
            snapshot_bytes,
            content_type="application/vnd.lodge.spatial-world-snapshot+json",
            source_kind="spatial_world_snapshot",
            source_id=provenance["id"],
        ),
        _declaration(
            "world_assets.tar",
            archive_bytes,
            content_type="application/vnd.lodge.spatial-world-assets+tar",
            source_kind="spatial_world_assets",
            source_id=provenance["id"],
        ),
    ]


def _unique_role_entities(roles: dict[str, list[dict[str, Any]]]) -> list[dict[str, Any]]:
    entities: dict[str, dict[str, Any]] = {}
    for members in roles.values():
        for entity in members:
            identifier = entity["entity_id"]
            if identifier in entities and entities[identifier] != entity:
                raise ValueError("acceptance roles disagree about one entity")
            entities[identifier] = entity
    return [entities[identifier] for identifier in sorted(entities)]


def _root_entity(root_id: str) -> dict[str, Any]:
    return {
        "id": root_id,
        "entity_type": "facility",
        "canonical_name": "Isaac acceptance workcell",
        "aliases": [],
        "properties": {},
        "state": None,
        "confidence": 1.0,
        "review_status": "approved",
        "geometry": {"kind": "site_model"},
        "frame": {
            "root": True,
            "position_m": [0.0, 0.0, 0.0],
            "orientation_quaternion": [0.0, 0.0, 0.0, 1.0],
            "frame_path_entity_ids": [root_id],
        },
    }


def _scene_entity(entity: dict[str, Any], root_id: str) -> dict[str, Any]:
    identifier = entity["entity_id"]
    return {
        "id": identifier,
        "entity_type": "acceptance_object",
        "canonical_name": entity["name"],
        "aliases": [],
        "properties": {},
        "state": None,
        "confidence": 1.0,
        "review_status": "approved",
        "geometry": {
            "kind": "box",
            "binding_id": identifier,
            "dimensions_m": entity["geometry"]["dimensions_m"],
        },
        "frame": {
            "root": False,
            "parent_entity_id": root_id,
            "position_m": entity["position_m"],
            "orientation_quaternion": entity["orientation_quaternion_xyzw"],
            "frame_path_entity_ids": [root_id, identifier],
        },
    }


def _environment_entity(root_id: str) -> dict[str, Any]:
    return {
        "id": ENVIRONMENT_ID,
        "entity_type": "fixture",
        "canonical_name": "Acceptance workcell barrier",
        "aliases": [],
        "properties": {},
        "state": None,
        "confidence": 1.0,
        "review_status": "approved",
        "geometry": {
            "kind": "box",
            "binding_id": ENVIRONMENT_ID,
            "dimensions_m": [0.2, 0.2, 0.3],
        },
        "frame": {
            "root": False,
            "parent_entity_id": root_id,
            "position_m": [0.65, -0.65, 0.15],
            "orientation_quaternion": [0.0, 0.0, 0.0, 1.0],
            "frame_path_entity_ids": [root_id, ENVIRONMENT_ID],
        },
    }


def _mesh_environment_entity(root_id: str, source_hash: str) -> dict[str, Any]:
    return {
        "id": MESH_ENVIRONMENT_ID,
        "entity_type": "fixture",
        "canonical_name": "Acceptance scanned barrier",
        "aliases": [],
        "properties": {},
        "state": None,
        "confidence": 1.0,
        "review_status": "approved",
        "geometry": {
            "kind": "glb",
            "binding_id": MESH_ENVIRONMENT_ID,
            "source_file_id": SOURCE_FILE_ID,
            "source_content_hash": source_hash,
            "storage_path": "acceptance/scanned-barrier.glb",
            "visual_node_paths": [["acceptance_mesh"]],
        },
        "frame": {
            "root": False,
            "parent_entity_id": root_id,
            "position_m": [5.0, 5.0, 0.0],
            "orientation_quaternion": [0.0, 0.0, 0.0, 1.0],
            "frame_path_entity_ids": [root_id, MESH_ENVIRONMENT_ID],
        },
    }


def _declaration(name: str, content: bytes, **metadata: str) -> dict[str, Any]:
    return {
        "name": name,
        "path": f"inputs/{name}",
        "filename": name,
        "size_bytes": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
        **metadata,
    }


def _triangle_glb() -> bytes:
    vertices = struct.pack("<9f", -1.0, -1.0, 0.0, 1.0, -1.0, 0.1, 0.0, 1.0, 0.0)
    document = json.dumps(
        {
            "asset": {"version": "2.0"},
            "buffers": [{"byteLength": len(vertices)}],
            "bufferViews": [{"buffer": 0, "byteLength": len(vertices)}],
            "accessors": [
                {
                    "bufferView": 0,
                    "componentType": 5126,
                    "count": 3,
                    "type": "VEC3",
                    "min": [-1.0, -1.0, 0.0],
                    "max": [1.0, 1.0, 0.1],
                }
            ],
            "meshes": [{"primitives": [{"attributes": {"POSITION": 0}}]}],
            "nodes": [{"mesh": 0, "name": "acceptance_mesh"}],
            "scene": 0,
            "scenes": [{"nodes": [0]}],
        },
        separators=(",", ":"),
    ).encode()
    document += b" " * (-len(document) % 4)
    vertices += b"\x00" * (-len(vertices) % 4)
    json_chunk = struct.pack("<I4s", len(document), b"JSON") + document
    binary_chunk = struct.pack("<I4s", len(vertices), b"BIN\x00") + vertices
    length = 12 + len(json_chunk) + len(binary_chunk)
    return b"glTF" + struct.pack("<II", 2, length) + json_chunk + binary_chunk


def _canonical_json(value: dict[str, Any]) -> bytes:
    return json.dumps(value, separators=(",", ":"), sort_keys=True).encode()


def _add_file(archive: tarfile.TarFile, name: str, content: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(content)
    info.mode = 0o600
    archive.addfile(info, io.BytesIO(content))


__all__ = ["ENVIRONMENT_ID", "MESH_ENVIRONMENT_ID", "stage_acceptance_world_inputs"]
