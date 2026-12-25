from __future__ import annotations

import hashlib
import io
import json
import tarfile
from pathlib import Path
from typing import Any, Callable

import pytest

from backend.tests.support.isaac_world_scene_helpers import (
    ROOT_ID,
    SITE_MODEL_ID,
    SNAPSHOT_ID,
    canonical_json,
    world_payloads,
)
from integrations.isaac_sim.world_scene import materialize_world_scene, role_entity


def _request() -> dict[str, Any]:
    return {
        "protocol_version": "lodge.external-task.v1",
        "operation_run_id": "11111111-1111-4111-8111-111111111111",
        "task_type": "isaac.franka.pick_place.v1",
        "world_snapshot": {
            "id": SNAPSHOT_ID,
            "site_model_id": SITE_MODEL_ID,
            "content_hash": "0" * 64,
            "captured_at": "2026-08-20T12:00:00+00:00",
        },
        "roles": {
            role: [
                {
                    "entity_id": identifier,
                    "name": role.title(),
                    "position_m": position,
                    "geometry": {"kind": "box", "dimensions_m": dimensions},
                }
            ]
            for role, identifier, position, dimensions in (
                (
                    "manipulator",
                    "22222222-2222-4222-8222-222222222222",
                    [0.0, 0.0, 0.0],
                    [0.6, 0.6, 1.2],
                ),
                (
                    "payload",
                    "33333333-3333-4333-8333-333333333333",
                    [0.25, 0.0, 0.1],
                    [0.1, 0.1, 0.2],
                ),
                (
                    "destination",
                    "44444444-4444-4444-8444-444444444444",
                    [0.4, -0.2, 0.0],
                    [0.5, 0.5, 0.1],
                ),
            )
        },
        "root_frame": {"entity_id": ROOT_ID},
        "parameters": {},
    }


def _write_task(tmp_path: Path, *, entity_glb: bool = False) -> tuple[Path, dict[str, Any], bytes]:
    request = _request()
    snapshot, assets = world_payloads(request, entity_glb=entity_glb)
    inputs = tmp_path / "inputs"
    inputs.mkdir()
    (inputs / "world_snapshot.json").write_bytes(snapshot)
    (inputs / "world_assets.tar").write_bytes(assets)
    request["world_snapshot"]["content_hash"] = hashlib.sha256(snapshot).hexdigest()
    request["input_artifacts"] = [
        _declaration(
            "world_snapshot.json",
            snapshot,
            source_kind="spatial_world_snapshot",
            source_id=SNAPSHOT_ID,
        ),
        _declaration(
            "world_assets.tar",
            assets,
            source_kind="spatial_world_assets",
            source_id=SNAPSHOT_ID,
        ),
    ]
    request_path = tmp_path / "request.json"
    request_path.write_bytes(canonical_json(request))
    return request_path, request, assets


def _declaration(name: str, content: bytes, **extra: str) -> dict[str, Any]:
    return {
        "name": name,
        "path": f"inputs/{name}",
        "filename": name,
        "size_bytes": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
        **extra,
    }


def _replace_archive(
    request_path: Path,
    request: dict[str, Any],
    transform: Callable[[tarfile.TarFile, tarfile.TarFile], None],
) -> None:
    archive_path = request_path.parent / "inputs" / "world_assets.tar"
    source_bytes = archive_path.read_bytes()
    replacement = io.BytesIO()
    with tarfile.open(fileobj=io.BytesIO(source_bytes), mode="r:") as source:
        with tarfile.open(fileobj=replacement, mode="w", format=tarfile.USTAR_FORMAT) as output:
            transform(source, output)
    content = replacement.getvalue()
    archive_path.write_bytes(content)
    request["input_artifacts"][1] = _declaration(
        "world_assets.tar",
        content,
        source_kind="spatial_world_assets",
        source_id=SNAPSHOT_ID,
    )
    request_path.write_bytes(canonical_json(request))


def _copy_members(source: tarfile.TarFile, output: tarfile.TarFile) -> None:
    for member in source.getmembers():
        stream = source.extractfile(member)
        assert stream is not None
        output.addfile(member, stream)


def test_materializes_complete_scene_and_uses_snapshot_entities(tmp_path: Path) -> None:
    request_path, request, _assets = _write_task(tmp_path, entity_glb=True)
    request["roles"]["payload"][0]["name"] = "Untrusted request override"
    request["roles"]["payload"][0]["position_m"] = [9.0, 9.0, 9.0]
    request_path.write_bytes(canonical_json(request))

    scene = materialize_world_scene(request_path)
    payload = role_entity(scene, "payload")
    manipulator = role_entity(scene, "manipulator")

    assert scene["schema"] == "lodge.external-world-scene.v1"
    assert len(scene["entities"]) == 4
    assert len(scene["relationships"]) == 1
    assert payload["canonical_name"] == "Payload"
    assert payload["frame"]["position_m"] == [0.25, 0.0, 0.1]
    assert manipulator["geometry"]["kind"] == "glb"
    assert manipulator["geometry"]["visual_node_paths"] == [
        ["robot"],
        ["robot", "arm"],
    ]
    assert (tmp_path / "world" / manipulator["geometry"]["path"]).is_file()
    assert manipulator["geometry"]["source_path"] == manipulator["geometry"]["path"]
    assert (tmp_path / "world" / scene["site_model"]["source_path"]).is_file()
    assert json.loads((tmp_path / "world" / "scene.json").read_bytes()) == scene
    assert materialize_world_scene(request_path) == scene


def test_materializes_auditable_spatial_belief_snapshot(tmp_path: Path) -> None:
    request_path, request, _assets = _write_task(tmp_path)
    snapshot_path = tmp_path / "inputs" / "world_snapshot.json"
    snapshot = json.loads(snapshot_path.read_bytes())
    snapshot["schema_version"] = 5
    snapshot["site_model"]["observed_at"] = "2026-08-20T11:59:00+00:00"
    payload = next(
        row
        for row in snapshot["entities"]
        if row["id"] == request["roles"]["payload"][0]["entity_id"]
    )
    payload["frame"]["belief"] = {
        "method": "robust_weighted_consensus",
        "status": "corroborated",
        "evidence_count": 2,
        "included_evidence_count": 2,
        "evidence": [],
    }
    payload["frame"]["constraints"] = [
        {
            "schema": "lodge.spatial-constraint.v1",
            "kind": "support",
            "status": "satisfied",
        }
    ]
    content = canonical_json(snapshot)
    snapshot_path.write_bytes(content)
    snapshot_hash = hashlib.sha256(content).hexdigest()
    request["world_snapshot"]["content_hash"] = snapshot_hash
    request["input_artifacts"][0] = _declaration(
        "world_snapshot.json",
        content,
        source_kind="spatial_world_snapshot",
        source_id=SNAPSHOT_ID,
    )

    def update_snapshot_hash(source: tarfile.TarFile, output: tarfile.TarFile) -> None:
        for member in source.getmembers():
            stream = source.extractfile(member)
            assert stream is not None
            member_content = stream.read()
            if member.name == "manifest.json":
                manifest = json.loads(member_content)
                manifest["world_snapshot_hash"] = snapshot_hash
                member_content = canonical_json(manifest)
            replacement = tarfile.TarInfo(member.name)
            replacement.size = len(member_content)
            output.addfile(replacement, io.BytesIO(member_content))

    _replace_archive(request_path, request, update_snapshot_hash)

    scene = materialize_world_scene(request_path)

    assert role_entity(scene, "payload")["frame"]["position_m"] == [0.25, 0.0, 0.1]


def test_rejects_role_identity_outside_frozen_snapshot(tmp_path: Path) -> None:
    request_path, request, _assets = _write_task(tmp_path)
    request["roles"]["payload"][0]["entity_id"] = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb"
    request_path.write_bytes(canonical_json(request))

    with pytest.raises(ValueError, match="outside the frozen snapshot"):
        materialize_world_scene(request_path)


def test_rejects_undeclared_archive_member(tmp_path: Path) -> None:
    request_path, request, _assets = _write_task(tmp_path)

    def add_extra(source: tarfile.TarFile, output: tarfile.TarFile) -> None:
        _copy_members(source, output)
        content = b"not declared"
        info = tarfile.TarInfo("extra.bin")
        info.size = len(content)
        output.addfile(info, io.BytesIO(content))

    _replace_archive(request_path, request, add_extra)

    with pytest.raises(ValueError, match="do not match its manifest"):
        materialize_world_scene(request_path)


def test_rejects_archive_symlink(tmp_path: Path) -> None:
    request_path, request, _assets = _write_task(tmp_path)

    def add_symlink(source: tarfile.TarFile, output: tarfile.TarFile) -> None:
        _copy_members(source, output)
        info = tarfile.TarInfo("escape")
        info.type = tarfile.SYMTYPE
        info.linkname = "../../outside"
        output.addfile(info)

    _replace_archive(request_path, request, add_symlink)

    with pytest.raises(ValueError, match="unsafe member"):
        materialize_world_scene(request_path)


def test_rejects_inner_asset_hash_mismatch(tmp_path: Path) -> None:
    request_path, request, _assets = _write_task(tmp_path)

    def corrupt_source(source: tarfile.TarFile, output: tarfile.TarFile) -> None:
        for member in source.getmembers():
            stream = source.extractfile(member)
            assert stream is not None
            content = b"corrupt" if member.name == "site_model/source.glb" else stream.read()
            replacement = tarfile.TarInfo(member.name)
            replacement.size = len(content)
            output.addfile(replacement, io.BytesIO(content))

    _replace_archive(request_path, request, corrupt_source)

    with pytest.raises(ValueError, match="world asset (size|hash) mismatch"):
        materialize_world_scene(request_path)


def test_rejects_symlinked_materialization_directory(tmp_path: Path) -> None:
    request_path, _request_body, _assets = _write_task(tmp_path)
    external = tmp_path / "external"
    external.mkdir()
    world = tmp_path / "world"
    world.mkdir()
    (world / "site_model").symlink_to(external, target_is_directory=True)

    with pytest.raises(ValueError, match="unsafe directory"):
        materialize_world_scene(request_path)

    assert not any(external.iterdir())


def test_rejects_geometry_mapping_not_present_in_snapshot(tmp_path: Path) -> None:
    request_path, request, _assets = _write_task(tmp_path)

    def add_mapping(source: tarfile.TarFile, output: tarfile.TarFile) -> None:
        manifest_member = source.getmember("manifest.json")
        manifest_stream = source.extractfile(manifest_member)
        assert manifest_stream is not None
        manifest = json.loads(manifest_stream.read())
        manifest["entity_geometries"].append(
            {
                "entity_id": "33333333-3333-4333-8333-333333333333",
                "binding_id": "33333333-3333-4333-8333-333333333333",
                "path": manifest["site_model"]["path"],
                "sha256": manifest["site_model"]["sha256"],
                "size_bytes": manifest["site_model"]["size_bytes"],
            }
        )
        manifest_bytes = canonical_json(manifest)
        info = tarfile.TarInfo("manifest.json")
        info.size = len(manifest_bytes)
        output.addfile(info, io.BytesIO(manifest_bytes))
        source_member = source.getmember("site_model/source.glb")
        source_stream = source.extractfile(source_member)
        assert source_stream is not None
        output.addfile(source_member, source_stream)

    _replace_archive(request_path, request, add_mapping)

    with pytest.raises(ValueError, match="mappings do not match"):
        materialize_world_scene(request_path)
