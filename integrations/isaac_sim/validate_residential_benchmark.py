#!/usr/bin/env python3
"""Run and verify the Isaac residential discovery benchmark."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import signal
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from .residential_capture import CAMERA_VIEWS
    from .residential_scene_spec import BENCHMARK_ID, ENTITY_SPECS
except ImportError:
    from residential_capture import CAMERA_VIEWS
    from residential_scene_spec import BENCHMARK_ID, ENTITY_SPECS


REQUIRED_ARTIFACTS = {"residential_scene.usda", "sensor_packet.json"}
for _view in CAMERA_VIEWS:
    REQUIRED_ARTIFACTS.update(
        {
            f"sensors/{_view.key}/rgb_0000.png",
            f"sensors/{_view.key}/distance_to_camera_0000.npy",
            f"evaluator/{_view.key}/semantic_segmentation_0000.png",
            f"evaluator/{_view.key}/semantic_segmentation_labels_0000.json",
        }
    )


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _write_json(path: Path, value: object) -> None:
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _validate_no_runtime_errors(stderr: str) -> None:
    prohibited = [line for line in stderr.splitlines() if "[Error]" in line or "Traceback" in line]
    if prohibited:
        raise ValueError(f"Isaac runtime emitted errors: {prohibited[:10]}")


def _validate_artifacts(artifact_dir: Path, manifest: dict[str, Any]) -> None:
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict):
        raise ValueError("benchmark manifest has no artifact inventory")
    missing = sorted(REQUIRED_ARTIFACTS - set(artifacts))
    if missing:
        raise ValueError(f"benchmark artifacts are missing: {missing}")
    for relative_path, expected in artifacts.items():
        if not isinstance(relative_path, str) or not isinstance(expected, dict):
            raise ValueError("benchmark artifact inventory is malformed")
        candidate = Path(relative_path)
        if candidate.is_absolute() or ".." in candidate.parts:
            raise ValueError(
                f"benchmark artifact path is outside the artifact directory: {relative_path}"
            )
        path = (artifact_dir / candidate).resolve()
        if not path.is_relative_to(artifact_dir.resolve()):
            raise ValueError(
                f"benchmark artifact path is outside the artifact directory: {relative_path}"
            )
        if not path.is_file():
            raise ValueError(f"benchmark artifact does not exist: {relative_path}")
        size = path.stat().st_size
        if size <= 0 or size != expected.get("bytes"):
            raise ValueError(f"benchmark artifact size mismatch: {relative_path}")
        if _sha256(path) != expected.get("sha256"):
            raise ValueError(f"benchmark artifact hash mismatch: {relative_path}")


def _validate_semantics(artifact_dir: Path) -> None:
    visible_classes = set()
    for view in CAMERA_VIEWS:
        labels_path = (
            artifact_dir / "evaluator" / view.key / "semantic_segmentation_labels_0000.json"
        )
        labels = json.loads(labels_path.read_text(encoding="utf-8"))
        for value in labels.values():
            if not isinstance(value, dict):
                continue
            class_name = value.get("class")
            if isinstance(class_name, str):
                visible_classes.add(class_name)
            visible_classes.update(
                label.removeprefix("class:")
                for label in value.values()
                if isinstance(label, str) and label.startswith("class:")
            )
    required_classes = {spec.semantic_class for spec in ENTITY_SPECS}
    missing = sorted(required_classes - visible_classes)
    if missing:
        raise ValueError(f"overview camera did not observe semantic classes: {missing}")


def _validate_sensor_packet(artifact_dir: Path) -> None:
    packet = json.loads((artifact_dir / "sensor_packet.json").read_text(encoding="utf-8"))
    captures = packet.get("captures")
    if packet.get("packet_version") != "benchmark.sensor-packet.v1":
        raise ValueError("sensor packet version is unsupported")
    if not isinstance(captures, list) or len(captures) != len(CAMERA_VIEWS):
        raise ValueError("sensor packet does not contain every configured camera")
    expected_ids = {view.key for view in CAMERA_VIEWS}
    observed_ids = {capture.get("camera_id") for capture in captures if isinstance(capture, dict)}
    if observed_ids != expected_ids:
        raise ValueError("sensor packet camera identities do not match the benchmark")
    serialized = json.dumps(packet).lower()
    if "semantic" in serialized or "evaluator" in serialized:
        raise ValueError("sensor packet leaks evaluator-only semantic truth")


def validate_manifest(artifact_dir: Path, stderr: str) -> dict[str, Any]:
    _validate_no_runtime_errors(stderr)
    manifest_path = artifact_dir / "manifest.json"
    if not manifest_path.is_file():
        raise ValueError("benchmark did not produce a manifest")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("benchmark_id") != BENCHMARK_ID or manifest.get("status") != "passed":
        raise ValueError("benchmark manifest does not report a passing known benchmark")
    if manifest.get("stage_composition") != "flattened":
        raise ValueError("benchmark physics composition is not frozen as a flattened stage")
    removed_assets = manifest.get("removed_external_asset_attributes")
    if (
        isinstance(removed_assets, bool)
        or not isinstance(removed_assets, int)
        or removed_assets < 0
    ):
        raise ValueError("benchmark physics stage has no external-asset sanitization record")
    removed_asset_metadata = manifest.get("removed_external_asset_metadata")
    if (
        isinstance(removed_asset_metadata, bool)
        or not isinstance(removed_asset_metadata, int)
        or removed_asset_metadata < 0
    ):
        raise ValueError("benchmark physics stage has no external-metadata sanitization record")
    version = manifest.get("isaac_version")
    if not isinstance(version, list) or not version or not str(version[0]).startswith("6."):
        raise ValueError("benchmark did not execute in Isaac Sim 6.x")
    records = manifest.get("entities")
    if not isinstance(records, list) or len(records) != len(ENTITY_SPECS):
        raise ValueError("benchmark entity registry is incomplete")
    by_key = {record.get("key"): record for record in records if isinstance(record, dict)}
    if len(by_key) != len(ENTITY_SPECS):
        raise ValueError("benchmark entity registry contains duplicate or invalid keys")
    entity_ids = [record.get("entity_id") for record in records]
    if len(set(entity_ids)) != len(entity_ids) or not all(
        isinstance(value, str) for value in entity_ids
    ):
        raise ValueError("benchmark entity identities are invalid")
    for spec in ENTITY_SPECS:
        record = by_key.get(spec.key)
        if not isinstance(record, dict):
            raise ValueError(f"benchmark entity is missing: {spec.key}")
        rigid_bodies = record.get("rigid_body_prim_paths")
        joints = record.get("joints")
        observation_prim_path = record.get("observation_prim_path")
        if not isinstance(rigid_bodies, list) or len(rigid_bodies) < spec.minimum_rigid_bodies:
            raise ValueError(f"benchmark lost required rigid bodies for {spec.key}")
        if not isinstance(joints, list) or len(joints) < spec.minimum_joints:
            raise ValueError(f"benchmark lost required joints for {spec.key}")
        if not isinstance(observation_prim_path, str) or not observation_prim_path.startswith(
            f"{spec.prim_path}/"
        ):
            raise ValueError(f"benchmark lost observation geometry for {spec.key}")
    refrigerator_collision = by_key["refrigerator"].get("manipulation_collision")
    if (
        not isinstance(refrigerator_collision, dict)
        or refrigerator_collision.get("kind") != "articulated_open_panel_shell_v1"
        or refrigerator_collision.get("rigid_body_prim_path")
        != by_key["refrigerator"].get("observation_prim_path")
        or refrigerator_collision.get("activation_mode") != "disable_after_physics_init_v1"
        or refrigerator_collision.get("suspended_rigid_body_prim_paths")
        != [by_key["fridge_cup"].get("observation_prim_path")]
        or refrigerator_collision.get("deinstanced_cabinet_body") is not True
        or len(refrigerator_collision.get("disabled_sealed_collider_paths", [])) != 2
        or len(refrigerator_collision.get("panel_prim_paths", [])) != 11
        or not str(refrigerator_collision.get("driven_door_body_prim_path", "")).startswith(
            f"{next(spec.prim_path for spec in ENTITY_SPECS if spec.key == 'refrigerator')}/"
        )
        or not refrigerator_collision.get("door_proxy_prim_path")
        or refrigerator_collision.get("door_proxy_mode") != "pre_actuation_occlusion_v1"
        or not isinstance(refrigerator_collision.get("shelf_top_m"), (int, float))
        or not refrigerator_collision.get("closed_joint_drive_prim_paths")
    ):
        raise ValueError("benchmark refrigerator has no attested open manipulation shell")
    if manifest.get("armed_collision_replacement_paths") != refrigerator_collision.get(
        "disabled_sealed_collider_paths"
    ):
        raise ValueError("benchmark collision replacements were not armed for scene loading")
    attestation = manifest.get("physics_attestation")
    checks = attestation.get("checks") if isinstance(attestation, dict) else None
    if (
        not isinstance(attestation, dict)
        or attestation.get("status") != "passed"
        or not isinstance(checks, list)
        or len(checks) != 3
    ):
        raise ValueError("benchmark physics attestation is incomplete")
    capture_drift = attestation.get("maximum_capture_drift_m")
    if not isinstance(capture_drift, (int, float)) or capture_drift > 0.002:
        raise ValueError("benchmark observations drifted from the attested physical state")
    _validate_artifacts(artifact_dir, manifest)
    _validate_semantics(artifact_dir)
    _validate_sensor_packet(artifact_dir)
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--isaac-python", type=Path, required=True)
    parser.add_argument(
        "--builder", type=Path, default=Path(__file__).with_name("build_residential_benchmark.py")
    )
    parser.add_argument("--timeout-seconds", type=float, default=900.0)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    if any(args.output_dir.iterdir()):
        parser.error("output directory must be empty so evidence cannot be overwritten")

    artifact_dir = args.output_dir / "artifacts"
    artifact_dir.mkdir(mode=0o700)
    stdout_path = args.output_dir / "stdout.log"
    stderr_path = args.output_dir / "stderr.log"
    acceptance_path = args.output_dir / "acceptance.json"
    started_at = datetime.now(timezone.utc)
    command = [
        str(args.isaac_python),
        str(args.builder),
        "--output-dir",
        str(artifact_dir),
        "--headless",
    ]
    try:
        with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
            process = subprocess.Popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
                start_new_session=True,
            )
            try:
                exit_code = process.wait(timeout=args.timeout_seconds)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGTERM)
                process.wait(timeout=15)
                raise RuntimeError("residential benchmark timed out")
        if exit_code != 0:
            raise RuntimeError(f"residential benchmark exited with {exit_code}")
        stderr_text = stderr_path.read_text(encoding="utf-8", errors="replace")
        manifest = validate_manifest(artifact_dir, stderr_text)
        acceptance = {
            "status": "passed",
            "benchmark_id": BENCHMARK_ID,
            "started_at": started_at.isoformat(),
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "command": command,
            "isaac_version": manifest["isaac_version"],
            "entity_count": len(manifest["entities"]),
            "physics_attestation": manifest["physics_attestation"],
            "stdout_sha256": _sha256(stdout_path),
            "stderr_sha256": _sha256(stderr_path),
            "manifest_sha256": _sha256(artifact_dir / "manifest.json"),
        }
    except Exception as exc:
        acceptance = {
            "status": "failed",
            "benchmark_id": BENCHMARK_ID,
            "started_at": started_at.isoformat(),
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "command": command,
            "error": str(exc),
            "stdout_sha256": _sha256(stdout_path) if stdout_path.exists() else None,
            "stderr_sha256": _sha256(stderr_path) if stderr_path.exists() else None,
        }
        _write_json(acceptance_path, acceptance)
        raise
    _write_json(acceptance_path, acceptance)
    print(json.dumps(acceptance, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
