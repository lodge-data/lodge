#!/usr/bin/env python3
"""Prepare the observation-only side of a residential reconstruction run."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from pathlib import Path
from typing import Any

try:
    from .residential_scene_spec import BENCHMARK_ID
    from .validate_residential_benchmark import validate_manifest
except ImportError:
    from residential_scene_spec import BENCHMARK_ID
    from validate_residential_benchmark import validate_manifest

OBSERVATION_BUNDLE_VERSION = "lodge.observation-bundle.v1"


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _bounded_relative_path(raw: object) -> Path:
    if not isinstance(raw, str) or not raw:
        raise ValueError("sensor packet artifact paths must be non-empty strings")
    path = Path(raw)
    if path.is_absolute() or ".." in path.parts:
        raise ValueError(f"sensor packet artifact path is unbounded: {raw!r}")
    return path


def observation_paths(packet: dict[str, Any]) -> list[Path]:
    captures = packet.get("captures")
    if not isinstance(captures, list) or not captures:
        raise ValueError("sensor packet has no captures")
    paths = [Path("sensor_packet.json")]
    for capture in captures:
        if not isinstance(capture, dict):
            raise ValueError("sensor packet capture must be an object")
        paths.extend(
            (
                _bounded_relative_path(capture.get("rgb_path")),
                _bounded_relative_path(capture.get("depth_path")),
            )
        )
    if len(paths) != len(set(paths)):
        raise ValueError("sensor packet repeats an observation artifact")
    return paths


def prepare_observation_bundle(source_dir: Path, output_dir: Path) -> dict[str, Any]:
    source_dir = source_dir.resolve()
    output_dir = output_dir.resolve()
    if output_dir.exists() and any(output_dir.iterdir()):
        raise ValueError("observation output directory must be empty")
    output_dir.mkdir(parents=True, mode=0o700, exist_ok=True)

    stderr_path = source_dir.parent / "stderr.log"
    stderr = stderr_path.read_text(encoding="utf-8") if stderr_path.is_file() else ""
    benchmark = validate_manifest(source_dir, stderr)
    packet_path = source_dir / "sensor_packet.json"
    packet = json.loads(packet_path.read_text(encoding="utf-8"))
    paths = observation_paths(packet)
    artifacts: dict[str, dict[str, Any]] = {}
    for relative in paths:
        source = (source_dir / relative).resolve()
        if not source.is_relative_to(source_dir) or not source.is_file():
            raise ValueError(f"observation artifact is unavailable: {relative}")
        destination = output_dir / relative
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        artifacts[str(relative)] = {
            "bytes": destination.stat().st_size,
            "sha256": sha256_file(destination),
        }

    manifest = {
        "schema_version": OBSERVATION_BUNDLE_VERSION,
        "benchmark_id": BENCHMARK_ID,
        "frame_id": packet.get("frame_id"),
        "sensor_packet": "sensor_packet.json",
        "artifacts": artifacts,
        "source_attestation": {
            "benchmark_status": benchmark.get("status"),
            "physics_status": benchmark.get("physics_attestation", {}).get("status"),
        },
    }
    manifest_path = output_dir / "observation_manifest.json"
    manifest_path.write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    return manifest


def validate_observation_bundle(bundle_dir: Path) -> dict[str, Any]:
    bundle_dir = bundle_dir.resolve()
    path = bundle_dir / "observation_manifest.json"
    manifest = json.loads(path.read_text(encoding="utf-8"))
    if manifest.get("schema_version") != OBSERVATION_BUNDLE_VERSION:
        raise ValueError("observation bundle schema version is unsupported")
    if manifest.get("benchmark_id") != BENCHMARK_ID:
        raise ValueError("observation bundle benchmark identity is invalid")
    artifacts = manifest.get("artifacts")
    if not isinstance(artifacts, dict) or not artifacts:
        raise ValueError("observation bundle has no artifact inventory")
    for raw, expected in artifacts.items():
        relative = _bounded_relative_path(raw)
        candidate = (bundle_dir / relative).resolve()
        if not candidate.is_relative_to(bundle_dir) or not candidate.is_file():
            raise ValueError(f"observation artifact is missing: {raw}")
        if not isinstance(expected, dict):
            raise ValueError(f"observation artifact record is invalid: {raw}")
        if candidate.stat().st_size != expected.get("bytes"):
            raise ValueError(f"observation artifact size mismatch: {raw}")
        if sha256_file(candidate) != expected.get("sha256"):
            raise ValueError(f"observation artifact hash mismatch: {raw}")
    packet = json.loads((bundle_dir / "sensor_packet.json").read_text(encoding="utf-8"))
    expected_paths = {str(path) for path in observation_paths(packet)}
    if set(artifacts) != expected_paths:
        raise ValueError("observation bundle inventory does not match the sensor packet")
    serialized = json.dumps(manifest).casefold()
    if "semantic_segmentation" in serialized or "evaluator/" in serialized:
        raise ValueError("observation bundle leaks evaluator-only truth")
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-dir", type=Path, required=True)
    parser.add_argument("--output-dir", type=Path, required=True)
    args = parser.parse_args()
    manifest = prepare_observation_bundle(args.source_dir, args.output_dir)
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
