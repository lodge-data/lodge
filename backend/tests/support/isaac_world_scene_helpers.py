"""Canonical external-world bundle fixtures shared by Isaac adapter tests."""

from __future__ import annotations

import hashlib
import io
import json
import struct
import tarfile
from typing import Any

from integrations.isaac_sim.bridge_server import TaskStore

ROOT_ID = "55555555-5555-4555-8555-555555555555"
SNAPSHOT_ID = "66666666-6666-4666-8666-666666666666"
SITE_MODEL_ID = "77777777-7777-4777-8777-777777777777"
SOURCE_FILE_ID = "88888888-8888-4888-8888-888888888888"


def canonical_json(value: dict[str, Any]) -> bytes:
    return json.dumps(
        value, ensure_ascii=False, allow_nan=False, separators=(",", ":"), sort_keys=True
    ).encode()


def minimal_glb() -> bytes:
    document = json.dumps({"asset": {"version": "2.0"}, "scene": 0, "scenes": [{}]}).encode()
    document += b" " * (-len(document) % 4)
    chunk = struct.pack("<I4s", len(document), b"JSON") + document
    return b"glTF" + struct.pack("<II", 2, 12 + len(chunk)) + chunk


def world_payloads(request: dict[str, object], *, entity_glb: bool = False) -> tuple[bytes, bytes]:
    roles = request["roles"]
    assert isinstance(roles, dict)
    role_entities = [member for members in roles.values() for member in members]
    site_source = minimal_glb()
    source_hash = hashlib.sha256(site_source).hexdigest()
    entities = [_root_entity()]
    entities.extend(_snapshot_entity(entity, parent_id=ROOT_ID) for entity in role_entities)
    geometry_manifest: list[dict[str, Any]] = []
    if entity_glb:
        entity = entities[1]
        entity["geometry"] = {
            "kind": "glb",
            "binding_id": entity["id"],
            "source_file_id": SOURCE_FILE_ID,
            "source_content_hash": source_hash,
            "storage_path": f"entity-geometry/{entity['id']}.glb",
            "visual_node_paths": [["robot"], ["robot", "arm"]],
        }
        geometry_manifest.append(
            {
                "entity_id": entity["id"],
                "binding_id": entity["id"],
                "path": f"entity_geometry/{source_hash}.glb",
                "sha256": source_hash,
                "size_bytes": len(site_source),
            }
        )
    snapshot = {
        "schema_version": 2,
        "captured_at": "2026-08-20T12:00:00+00:00",
        "captured_by": None,
        "label": "Isaac bridge fixture world",
        "source_operation_run_id": None,
        "project_id": "99999999-9999-4999-8999-999999999999",
        "tenant_id": None,
        "project_branch_id": None,
        "site_model": {
            "id": SITE_MODEL_ID,
            "facility_entity_id": ROOT_ID,
            "name": "Fixture world",
            "version": 1,
            "source_format": "glb",
            "manifest": {},
            "source_file": {
                "id": SOURCE_FILE_ID,
                "content_hash": source_hash,
                "content_type": "model/gltf-binary",
                "size_bytes": len(site_source),
            },
        },
        "entities": entities,
        "relationships": [
            {
                "id": "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa",
                "from_entity_id": role_entities[0]["entity_id"],
                "to_entity_id": role_entities[1]["entity_id"],
                "relationship_type": "can_manipulate",
                "properties": {"confidence": 1.0},
                "valid_from": None,
                "valid_to": None,
            }
        ],
    }
    snapshot_bytes = canonical_json(snapshot)
    snapshot_hash = hashlib.sha256(snapshot_bytes).hexdigest()
    manifest = {
        "schema": "lodge.spatial-world-assets.v1",
        "world_snapshot_id": SNAPSHOT_ID,
        "world_snapshot_hash": snapshot_hash,
        "site_model": {
            "id": SITE_MODEL_ID,
            "source_format": "glb",
            "path": "site_model/source.glb",
            "sha256": source_hash,
            "size_bytes": len(site_source),
            "content_type": "model/gltf-binary",
        },
        "entity_geometries": geometry_manifest,
    }
    archive_buffer = io.BytesIO()
    with tarfile.open(fileobj=archive_buffer, mode="w", format=tarfile.USTAR_FORMAT) as archive:
        _add_tar_file(archive, "manifest.json", canonical_json(manifest))
        _add_tar_file(archive, "site_model/source.glb", site_source)
        if entity_glb:
            _add_tar_file(archive, f"entity_geometry/{source_hash}.glb", site_source)
    return snapshot_bytes, archive_buffer.getvalue()


def stage_world_inputs(store: TaskStore, request: dict[str, object]) -> None:
    snapshot_bytes, archive_bytes = world_payloads(request)
    snapshot = request["world_snapshot"]
    assert isinstance(snapshot, dict)
    snapshot["content_hash"] = hashlib.sha256(snapshot_bytes).hexdigest()
    request["input_artifacts"] = [
        {
            **_stage(
                store,
                request=request,
                name="world_snapshot.json",
                content=snapshot_bytes,
                content_type="application/vnd.lodge.spatial-world-snapshot+json",
            ),
            "source_kind": "spatial_world_snapshot",
            "source_id": snapshot["id"],
            "filename": "world_snapshot.json",
        },
        {
            **_stage(
                store,
                request=request,
                name="world_assets.tar",
                content=archive_bytes,
                content_type="application/vnd.lodge.spatial-world-assets+tar",
            ),
            "source_kind": "spatial_world_assets",
            "source_id": snapshot["id"],
            "filename": "world_assets.tar",
        },
    ]


def _stage(
    store: TaskStore,
    *,
    request: dict[str, object],
    name: str,
    content: bytes,
    content_type: str,
) -> dict[str, Any]:
    return store.stage_input(
        task_id=str(request["operation_run_id"]),
        name=name,
        source=io.BytesIO(content),
        size_bytes=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
        content_type=content_type,
    )


def _root_entity() -> dict[str, Any]:
    return {
        "id": ROOT_ID,
        "entity_type": "room",
        "canonical_name": "Fixture room",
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
            "frame_path_entity_ids": [ROOT_ID],
        },
    }


def _snapshot_entity(entity: object, *, parent_id: str) -> dict[str, Any]:
    assert isinstance(entity, dict)
    identifier = str(entity["entity_id"])
    return {
        "id": identifier,
        "entity_type": "fixture",
        "canonical_name": entity["name"],
        "aliases": [],
        "properties": {"source": "frozen snapshot"},
        "state": {"availability": "available"},
        "confidence": 0.95,
        "review_status": "approved",
        "geometry": {
            "kind": "box",
            "binding_id": identifier,
            "dimensions_m": entity["geometry"]["dimensions_m"],
        },
        "frame": {
            "root": False,
            "parent_entity_id": parent_id,
            "position_m": entity["position_m"],
            "orientation_quaternion": [0.0, 0.0, 0.0, 1.0],
            "frame_path_entity_ids": [parent_id, identifier],
        },
    }


def _add_tar_file(archive: tarfile.TarFile, name: str, content: bytes) -> None:
    info = tarfile.TarInfo(name)
    info.size = len(content)
    info.mode = 0o600
    archive.addfile(info, io.BytesIO(content))


__all__ = ["canonical_json", "minimal_glb", "stage_world_inputs", "world_payloads"]
