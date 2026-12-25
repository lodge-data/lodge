from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from integrations.isaac_sim.residential_capture import CAMERA_VIEWS
from integrations.isaac_sim.residential_scene_spec import BENCHMARK_ID, ENTITY_SPECS
from integrations.isaac_sim.validate_residential_benchmark import (
    REQUIRED_ARTIFACTS,
    validate_manifest,
)


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _write_valid_fixture(root: Path) -> dict[str, object]:
    labels = {
        str(index): {"class": semantic_class}
        for index, semantic_class in enumerate(
            sorted({spec.semantic_class for spec in ENTITY_SPECS}),
            start=1,
        )
    }
    for relative_path in REQUIRED_ARTIFACTS:
        path = root / relative_path
        path.parent.mkdir(parents=True, exist_ok=True)
        if relative_path == "sensor_packet.json":
            packet = {
                "packet_version": "benchmark.sensor-packet.v1",
                "captures": [{"camera_id": view.key} for view in CAMERA_VIEWS],
            }
            path.write_text(json.dumps(packet), encoding="utf-8")
        elif relative_path.endswith("semantic_segmentation_labels_0000.json"):
            path.write_text(json.dumps(labels), encoding="utf-8")
        else:
            path.write_bytes(f"fixture:{relative_path}".encode())
    artifacts = {
        relative_path: {
            "bytes": (root / relative_path).stat().st_size,
            "sha256": _sha256(root / relative_path),
        }
        for relative_path in REQUIRED_ARTIFACTS
    }
    fridge_cup_prim_path = next(spec.prim_path for spec in ENTITY_SPECS if spec.key == "fridge_cup")
    manifest: dict[str, object] = {
        "benchmark_id": BENCHMARK_ID,
        "status": "passed",
        "stage_composition": "flattened",
        "removed_external_asset_attributes": 4,
        "removed_external_asset_metadata": 2,
        "isaac_version": ["6.0.1"],
        "physics_attestation": {
            "status": "passed",
            "checks": [{}, {}, {}],
            "maximum_capture_drift_m": 0.0,
        },
        "armed_collision_replacement_paths": [
            f"{next(spec for spec in ENTITY_SPECS if spec.key == 'refrigerator').prim_path}/"
            f"{collider}"
            for collider in ("sealed_collider", "drawer_collider")
        ],
        "entities": [
            {
                "key": spec.key,
                "entity_id": spec.entity_id,
                "rigid_body_prim_paths": [
                    f"{spec.prim_path}/rigid_{index}" for index in range(spec.minimum_rigid_bodies)
                ],
                "joints": [
                    {"prim_path": f"{spec.prim_path}/joint_{index}"}
                    for index in range(spec.minimum_joints)
                ],
                "observation_prim_path": f"{spec.prim_path}/rigid_0",
                **(
                    {
                        "manipulation_collision": {
                            "kind": "articulated_open_panel_shell_v1",
                            "rigid_body_prim_path": f"{spec.prim_path}/rigid_0",
                            "activation_mode": "disable_after_physics_init_v1",
                            "suspended_rigid_body_prim_paths": [
                                f"{fridge_cup_prim_path}/rigid_0"
                            ],
                            "deinstanced_cabinet_body": True,
                            "disabled_sealed_collider_paths": [
                                f"{spec.prim_path}/sealed_collider",
                                f"{spec.prim_path}/drawer_collider",
                            ],
                            "panel_prim_paths": [
                                f"{spec.prim_path}/rigid_0/ManipulationCollision/panel_{index}"
                                for index in range(11)
                            ],
                            "driven_door_body_prim_path": f"{spec.prim_path}/door",
                            "door_proxy_prim_path": f"{spec.prim_path}/door/proxy",
                            "door_proxy_mode": "pre_actuation_occlusion_v1",
                            "shelf_top_m": 0.835,
                            "closed_joint_drive_prim_paths": [
                                f"{spec.prim_path}/joint_{index}"
                                for index in range(spec.minimum_joints)
                            ],
                        }
                    }
                    if spec.key == "refrigerator"
                    else {}
                ),
            }
            for spec in ENTITY_SPECS
        ],
        "artifacts": artifacts,
    }
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    return manifest


def test_scene_spec_has_stable_unique_identity() -> None:
    assert len({spec.key for spec in ENTITY_SPECS}) == len(ENTITY_SPECS)
    assert len({spec.entity_id for spec in ENTITY_SPECS}) == len(ENTITY_SPECS)
    assert all(spec.asset_path.endswith(".usd") for spec in ENTITY_SPECS)
    assert all(0.1 <= spec.uniform_scale <= 10.0 for spec in ENTITY_SPECS)


def test_back_wall_fixtures_face_the_room_and_contained_cup_is_inside() -> None:
    by_key = {spec.key: spec for spec in ENTITY_SPECS}

    assert all(
        by_key[key].rotation_z_degrees == 180.0
        for key in ("refrigerator", "oven", "dishwasher", "cabinet")
    )
    assert abs(by_key["fridge_cup"].position_m[1] - by_key["refrigerator"].position_m[1]) < 0.4


def test_validate_manifest_accepts_complete_physical_evidence(tmp_path: Path) -> None:
    _write_valid_fixture(tmp_path)

    manifest = validate_manifest(tmp_path, "Isaac initialized normally")

    assert manifest["status"] == "passed"


def test_validate_manifest_rejects_runtime_error(tmp_path: Path) -> None:
    _write_valid_fixture(tmp_path)

    with pytest.raises(ValueError, match="runtime emitted errors"):
        validate_manifest(tmp_path, "[Error] invalid articulation")


def test_validate_manifest_rejects_missing_articulation(tmp_path: Path) -> None:
    manifest = _write_valid_fixture(tmp_path)
    refrigerator = next(
        entity for entity in manifest["entities"] if entity["key"] == "refrigerator"
    )
    refrigerator["joints"] = []
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ValueError, match="required joints for refrigerator"):
        validate_manifest(tmp_path, "")


def test_validate_manifest_rejects_missing_open_manipulation_shell(tmp_path: Path) -> None:
    manifest = _write_valid_fixture(tmp_path)
    refrigerator = next(
        entity for entity in manifest["entities"] if entity["key"] == "refrigerator"
    )
    refrigerator.pop("manipulation_collision")
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ValueError, match="open manipulation shell"):
        validate_manifest(tmp_path, "")


def test_validate_manifest_rejects_unrestrained_refrigerator_joints(tmp_path: Path) -> None:
    manifest = _write_valid_fixture(tmp_path)
    refrigerator = next(
        entity for entity in manifest["entities"] if entity["key"] == "refrigerator"
    )
    refrigerator["manipulation_collision"]["closed_joint_drive_prim_paths"] = []
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ValueError, match="open manipulation shell"):
        validate_manifest(tmp_path, "")


def test_validate_manifest_rejects_unfrozen_stage_composition(tmp_path: Path) -> None:
    manifest = _write_valid_fixture(tmp_path)
    manifest["stage_composition"] = "referenced"
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ValueError, match="composition is not frozen"):
        validate_manifest(tmp_path, "")


def test_validate_manifest_requires_external_metadata_sanitization(tmp_path: Path) -> None:
    manifest = _write_valid_fixture(tmp_path)
    manifest.pop("removed_external_asset_metadata")
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ValueError, match="external-metadata sanitization"):
        validate_manifest(tmp_path, "")


def test_validate_manifest_rejects_tampered_artifact(tmp_path: Path) -> None:
    _write_valid_fixture(tmp_path)
    (tmp_path / "residential_scene.usda").write_text("tampered", encoding="utf-8")

    with pytest.raises(ValueError, match="artifact size mismatch"):
        validate_manifest(tmp_path, "")


def test_validate_manifest_rejects_artifact_outside_evidence_directory(tmp_path: Path) -> None:
    manifest = _write_valid_fixture(tmp_path)
    outside = tmp_path.parent / "outside-evidence.txt"
    outside.write_text("not benchmark evidence", encoding="utf-8")
    manifest["artifacts"]["../outside-evidence.txt"] = {
        "bytes": outside.stat().st_size,
        "sha256": _sha256(outside),
    }
    (tmp_path / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")

    with pytest.raises(ValueError, match="outside the artifact directory"):
        validate_manifest(tmp_path, "")
