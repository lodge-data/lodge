#!/usr/bin/env python3
"""Run and attest a fixed-view versus active-perception Isaac comparison."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import signal
import subprocess
import sys
import time
from copy import deepcopy
from pathlib import Path
from typing import Any

try:
    from .acceptance_evaluator_world import (
        PHYSICAL_ENVIRONMENT_POSITION_M,
        PHYSICAL_ITEM_POSITION_M,
    )
    from .acceptance_request import ITEM_ID, OBSERVER_ID, SECONDARY_OBSERVER_ID
    from .acceptance_world_inputs import ENVIRONMENT_ID
except ImportError:
    from acceptance_evaluator_world import (  # type: ignore[no-redef]
        PHYSICAL_ENVIRONMENT_POSITION_M,
        PHYSICAL_ITEM_POSITION_M,
    )
    from acceptance_request import (  # type: ignore[no-redef]
        ITEM_ID,
        OBSERVER_ID,
        SECONDARY_OBSERVER_ID,
    )
    from acceptance_world_inputs import ENVIRONMENT_ID  # type: ignore[no-redef]

SCHEMA = "lodge.isaac-active-perception-comparison.v1"
INTER_ARM_COOLDOWN_SECONDS = 5
MAX_JSON_BYTES = 2 * 1024 * 1024
MAX_EVENT_BYTES = 256 * 1024
MAX_EVENTS = 100_001


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _json(path: Path) -> dict[str, Any]:
    content = path.read_bytes()
    if not content or len(content) > MAX_JSON_BYTES:
        raise ValueError(f"{path.name} has an invalid size")
    payload = json.loads(content)
    if not isinstance(payload, dict):
        raise ValueError(f"{path.name} must contain one JSON object")
    return payload


def _events(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    with path.open("rb") as source:
        for line_number, line in enumerate(source, start=1):
            if line_number > MAX_EVENTS:
                raise ValueError(f"{path.name} exceeds the event limit")
            if len(line) > MAX_EVENT_BYTES:
                raise ValueError(f"{path.name} contains an oversized event")
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError(f"{path.name} contains a non-object event")
            rows.append(row)
    return rows


def _normalized_request(request: dict[str, Any]) -> dict[str, Any]:
    normalized = deepcopy(request)
    parameters = normalized.get("parameters")
    sensors = parameters.get("line_of_sight_sensor") if isinstance(parameters, dict) else None
    if not isinstance(sensors, list):
        raise ValueError("comparison request has no sensor fleet")
    for sensor in sensors:
        if not isinstance(sensor, dict):
            raise ValueError("comparison request contains a malformed sensor")
        sensor.pop("active_viewpoint", None)
    return normalized


def _target_observations(
    events: list[dict[str, Any]], target_entity_id: str
) -> list[dict[str, Any]]:
    observations: list[dict[str, Any]] = []
    for event in events:
        row = event.get("observation") if event.get("kind") == "observation" else None
        if not isinstance(row, dict):
            continue
        candidates = row.get("identity_candidates", [])
        if row.get("observer_entity_id") not in {OBSERVER_ID, SECONDARY_OBSERVER_ID}:
            continue
        if row.get("entity_id") == target_entity_id or any(
            isinstance(candidate, dict) and candidate.get("entity_id") == target_entity_id
            for candidate in candidates
        ):
            observations.append(row)
    return observations


def _arm_summary(directory: Path, target_entity_id: str) -> dict[str, Any]:
    manifest_path = directory / "acceptance.json"
    events_path = directory / "events.jsonl"
    manifest = _json(manifest_path)
    target_rows = _target_observations(_events(events_path), target_entity_id)
    physical_position = (
        PHYSICAL_ITEM_POSITION_M
        if target_entity_id == ITEM_ID
        else PHYSICAL_ENVIRONMENT_POSITION_M
    )
    errors = [
        math.dist(
            tuple(float(value) for value in row["position_m"]),
            physical_position,
        )
        for row in target_rows
    ]
    sensors = manifest.get("controller_result", {}).get("line_of_sight_sensor", [])
    active_viewpoints = sum(
        1
        for sensor in sensors
        if isinstance(sensor, dict) and isinstance(sensor.get("active_viewpoint"), dict)
    )
    sources = sorted(
        {
            str(row["observer_entity_id"])
            for row in target_rows
            if row.get("observer_entity_id") in {OBSERVER_ID, SECONDARY_OBSERVER_ID}
        }
    )
    return {
        "acceptance_sha256": _sha256(manifest_path),
        "event_stream_sha256": _sha256(events_path),
        "final_payload_error_m": manifest.get("position_error_m"),
        "localized_target": bool(target_rows),
        "maximum_target_error_m": max(errors) if errors else None,
        "mean_target_error_m": sum(errors) / len(errors) if errors else None,
        "moving_observer_count": active_viewpoints,
        "observation_count": manifest.get("observation_count"),
        "source_observer_entity_ids": sources,
        "status": manifest.get("status"),
        "target_observation_count": len(target_rows),
    }


def compare_runs(
    output_dir: Path, *, evaluation_target: str = "environment"
) -> dict[str, Any]:
    fixed_dir = output_dir / "fixed"
    active_dir = output_dir / "active"
    fixed_manifest = _json(fixed_dir / "acceptance.json")
    active_manifest = _json(active_dir / "acceptance.json")
    if fixed_manifest.get("status") != "passed" or active_manifest.get("status") != "passed":
        raise ValueError("both comparison arms must pass standalone runtime acceptance")
    if fixed_manifest.get("perception_mode") != "fixed":
        raise ValueError("fixed arm did not attest fixed perception")
    if active_manifest.get("perception_mode") != "active":
        raise ValueError("active arm did not attest active perception")
    if any(
        manifest.get("evaluation_target") != evaluation_target
        for manifest in (fixed_manifest, active_manifest)
    ):
        raise ValueError("comparison arm attested the wrong evaluation target")
    immutable_fields = (
        "belief_snapshot_sha256",
        "evaluator_world_sha256",
        "source_revision",
        "world_assets_sha256",
    )
    mismatched = [
        field
        for field in immutable_fields
        if fixed_manifest.get(field) != active_manifest.get(field)
    ]
    if mismatched:
        raise ValueError(f"comparison arms differ in immutable inputs: {mismatched}")
    fixed_request = _json(fixed_dir / "request.json")
    active_request = _json(active_dir / "request.json")
    if _normalized_request(fixed_request) != _normalized_request(active_request):
        raise ValueError("comparison requests differ beyond active-viewpoint policy")
    target_entity_id = ITEM_ID if evaluation_target == "payload-replan" else ENVIRONMENT_ID
    fixed = _arm_summary(fixed_dir, target_entity_id)
    active = _arm_summary(active_dir, target_entity_id)
    if fixed["localized_target"] or fixed["moving_observer_count"] != 0:
        raise ValueError("fixed-view arm did not remain blind and stationary")
    if not active["localized_target"] or active["moving_observer_count"] != 2:
        raise ValueError("active arm did not move both observers and localize the target")
    if active["source_observer_entity_ids"] != sorted([OBSERVER_ID, SECONDARY_OBSERVER_ID]):
        raise ValueError("active arm did not retain evidence from both observers")
    if evaluation_target == "payload-replan":
        fixed_error = fixed["final_payload_error_m"]
        active_error = active["final_payload_error_m"]
        if (
            not isinstance(fixed_error, (int, float))
            or not isinstance(active_error, (int, float))
            or fixed_error <= 0.05
            or active_error > 0.05
            or active_error >= fixed_error
        ):
            raise ValueError("active evidence did not improve the physical payload outcome")
    return {
        "schema": SCHEMA,
        "status": "passed",
        "source_revision": active_manifest["source_revision"],
        "controlled_inputs": {
            field: active_manifest[field]
            for field in immutable_fields
            if field != "source_revision"
        },
        "fixed": fixed,
        "active": active,
        "outcome": {
            "fixed_localized_target": False,
            "active_localized_target": True,
            "additional_target_observations": active["target_observation_count"],
            "payload_error_improvement_m": (
                fixed["final_payload_error_m"] - active["final_payload_error_m"]
            ),
        },
    }


def _run_arm(
    *,
    validator: Path,
    output_dir: Path,
    mode: str,
    isaac_python: Path,
    timeout_seconds: float,
    evaluation_target: str = "environment",
) -> None:
    stdout_path = output_dir.parent / f"{mode}-validator.stdout.log"
    stderr_path = output_dir.parent / f"{mode}-validator.stderr.log"
    command = [
        sys.executable,
        str(validator),
        "--output-dir",
        str(output_dir),
        "--isaac-python",
        str(isaac_python),
        "--timeout-seconds",
        str(timeout_seconds),
        "--perception-mode",
        mode,
        "--evaluation-target",
        evaluation_target,
    ]
    with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
        process = subprocess.Popen(
            command,
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            start_new_session=True,
        )
        try:
            return_code = process.wait(timeout=timeout_seconds + 30)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=5)
            raise RuntimeError(f"{mode} perception validator exceeded its timeout") from None
    if return_code != 0:
        raise RuntimeError(
            f"{mode} perception arm failed with exit code {return_code}; "
            f"inspect {stderr_path}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--isaac-python", type=Path, default=Path("/isaac-sim/python.sh"))
    parser.add_argument("--timeout-seconds", type=float, default=900)
    parser.add_argument(
        "--evaluation-target",
        choices=("environment", "payload-replan"),
        default="environment",
    )
    args = parser.parse_args()
    if args.timeout_seconds <= 0:
        parser.error("timeout must be positive")
    args.output_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    if any(args.output_dir.iterdir()):
        parser.error("output directory must be empty so evidence cannot be overwritten")
    args.output_dir.chmod(0o700)
    validator = Path(__file__).with_name("validate_runtime.py")
    for index, mode in enumerate(("fixed", "active")):
        _run_arm(
            validator=validator,
            output_dir=args.output_dir / mode,
            mode=mode,
            isaac_python=args.isaac_python,
            timeout_seconds=args.timeout_seconds,
            evaluation_target=args.evaluation_target,
        )
        if index == 0:
            time.sleep(INTER_ARM_COOLDOWN_SECONDS)
    comparison = compare_runs(args.output_dir, evaluation_target=args.evaluation_target)
    comparison_path = args.output_dir / "comparison.json"
    comparison_path.write_text(
        json.dumps(comparison, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    print(json.dumps({**comparison, "comparison_sha256": _sha256(comparison_path)}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
