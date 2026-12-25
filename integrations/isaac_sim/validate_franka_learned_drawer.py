#!/usr/bin/env python3
"""Run and attest the real Isaac Sim learned Franka drawer task."""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import signal
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from .acceptance_observation import validate_observation
    from .acceptance_world_inputs import stage_acceptance_world_inputs
    from .franka_drawer_contract import LEARNED_TASK_TYPE
    from .motion_policy_evidence import canonical_json, validate_evidence_archive
    from .validate_runtime import (
        _available_hashes,
        _gpu_inventory,
        _write_json,
        read_events,
    )
except ImportError:
    from acceptance_observation import validate_observation
    from acceptance_world_inputs import stage_acceptance_world_inputs
    from franka_drawer_contract import LEARNED_TASK_TYPE
    from motion_policy_evidence import canonical_json, validate_evidence_archive
    from validate_runtime import (
        _available_hashes,
        _gpu_inventory,
        _write_json,
        read_events,
    )

PROTOCOL_VERSION = "lodge.external-task.v1"
ROOT_ID = "30000000-0000-4000-8000-000000000001"
MANIPULATOR_ID = "30000000-0000-4000-8000-000000000002"
CABINET_ID = "30000000-0000-4000-8000-000000000003"
DRAWER_ID = "30000000-0000-4000-8000-000000000004"
TARGET_ID = "30000000-0000-4000-8000-000000000005"
OPERATION_RUN_ID = "30000000-0000-4000-8000-000000000006"
WORLD_SNAPSHOT_ID = "30000000-0000-4000-8000-000000000007"
SITE_MODEL_ID = "30000000-0000-4000-8000-000000000008"
REQUESTED_OPENING_M = 0.3


def _entity(
    entity_id: str,
    name: str,
    position_m: list[float],
    dimensions_m: list[float],
) -> dict[str, Any]:
    return {
        "entity_id": entity_id,
        "name": name,
        "position_m": position_m,
        "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
        "geometry": {"kind": "box", "dimensions_m": dimensions_m},
    }


def acceptance_request() -> dict[str, Any]:
    drawer_position = [0.5, 0.0, 0.8]
    return {
        "protocol_version": PROTOCOL_VERSION,
        "operation_run_id": OPERATION_RUN_ID,
        "task_type": LEARNED_TASK_TYPE,
        "world_snapshot": {
            "id": WORLD_SNAPSHOT_ID,
            "content_hash": "b" * 64,
            "captured_at": "2026-08-25T00:00:00+00:00",
            "site_model_id": SITE_MODEL_ID,
        },
        "roles": {
            "manipulator": [
                _entity(
                    MANIPULATOR_ID,
                    "Franka manipulator",
                    [0.0, 0.0, 0.0],
                    [0.6, 0.6, 0.9],
                )
            ],
            "cabinet": [
                _entity(
                    CABINET_ID,
                    "Sektion cabinet",
                    [0.8, 0.0, 0.4],
                    [0.8, 0.6, 0.8],
                )
            ],
            "drawer": [_entity(DRAWER_ID, "Top drawer", drawer_position, [0.6, 0.5, 0.2])],
            "target": [
                _entity(
                    TARGET_ID,
                    "Open drawer target",
                    [drawer_position[0] - REQUESTED_OPENING_M, *drawer_position[1:]],
                    [0.05, 0.05, 0.05],
                )
            ],
        },
        "root_frame": {"entity_id": ROOT_ID, "name": "Learned drawer workcell"},
        "parameters": {
            "manipulator_role": "manipulator",
            "cabinet_role": "cabinet",
            "drawer_role": "drawer",
            "target_role": "target",
            "maximum_physics_steps": 600,
            "observation_interval_steps": 10,
            "goal_tolerance_m": 0.05,
            "arm_position_tolerance_radians": 0.02,
            "gripper_position_tolerance_m": 0.002,
            "arm_target_limit_overshoot_radians": 2.0,
            "gripper_target_limit_overshoot_m": 2.0,
        },
    }


def validate_events(
    events: list[dict[str, Any]],
    *,
    motion_source: str = "learned",
) -> dict[str, Any]:
    if motion_source not in {"learned", "recorded"}:
        raise ValueError("Franka drawer validation motion source is unsupported")
    errors = [event for event in events if event.get("kind") == "error"]
    results = [event for event in events if event.get("kind") == "result"]
    observations = [
        event.get("observation") for event in events if event.get("kind") == "observation"
    ]
    if errors:
        raise ValueError(f"Isaac emitted an error event: {errors[-1].get('error')}")
    if not any(event.get("kind") == "progress" for event in events):
        raise ValueError("Isaac emitted no learned drawer progress")
    if len(results) != 1 or events[-1] is not results[0]:
        raise ValueError("Isaac must emit exactly one terminal result as its final event")
    if not observations or not all(isinstance(row, dict) for row in observations):
        raise ValueError("Isaac emitted no valid learned drawer observations")
    for observation in observations:
        validate_observation(
            observation,
            allowed_entity_ids={DRAWER_ID},
            root_entity_id=ROOT_ID,
            sensor_target_entity_id=DRAWER_ID,
            observer_entity_ids=set(),
        )
        if observation["entity_id"] != DRAWER_ID:
            raise ValueError("learned drawer runner observed an unrelated ontology entity")
    result = results[0].get("result")
    expected_controller = (
        "FrankaOpenDrawerPolicy" if motion_source == "learned" else "RecordedMotionPolicy"
    )
    if (
        not isinstance(result, dict)
        or result.get("controller") != expected_controller
        or result.get("motion_source") != motion_source
    ):
        raise ValueError("terminal result does not identify the requested Franka motion source")
    if result.get("world_snapshot", {}).get("id") != WORLD_SNAPSHOT_ID:
        raise ValueError("terminal result lost the pinned world snapshot identity")
    final_opening = result.get("final_opening_m")
    tolerance = result.get("goal_tolerance_m")
    if not isinstance(final_opening, (int, float)) or not isinstance(tolerance, (int, float)):
        raise ValueError("terminal result has no numeric drawer completion measurement")
    if float(final_opening) + float(tolerance) < REQUESTED_OPENING_M:
        raise ValueError("learned policy did not reach the requested drawer opening")
    inference_count = result.get("inference_count")
    if not isinstance(inference_count, int) or inference_count <= 0:
        raise ValueError("learned policy emitted no governed inference evidence")
    metrics = result.get("execution_metrics")
    if not isinstance(metrics, dict) or set(metrics) != {"goal_error_m", "duration_seconds"}:
        raise ValueError("learned policy did not emit comparable execution metrics")
    if not all(
        isinstance(metrics[name], (int, float)) and math.isfinite(float(metrics[name]))
        for name in metrics
    ):
        raise ValueError("learned policy execution metrics must be finite")
    outputs = result.get("output_artifacts")
    if not isinstance(outputs, list) or {item.get("name") for item in outputs} != {
        "task-report.json",
        "motion-policy-evidence.tar",
    }:
        raise ValueError("learned policy did not declare complete output evidence")
    return {
        "controller_result": result,
        "event_count": len(events),
        "observation_count": len(observations),
    }


def validate_outputs(output_dir: Path, result: dict[str, Any]) -> dict[str, Path]:
    declarations = result["output_artifacts"]
    expected = {
        "task-report.json": output_dir / "outputs" / "task-report.json",
        "motion-policy-evidence.tar": output_dir / "outputs" / "motion-policy-evidence.tar",
    }
    for declaration in declarations:
        name = declaration["name"]
        path = expected[name]
        content = path.read_bytes()
        if declaration.get("path") != f"outputs/{name}":
            raise ValueError("learned drawer output path is invalid")
        if declaration.get("size_bytes") != len(content):
            raise ValueError("learned drawer output size does not match its declaration")
        if declaration.get("sha256") != hashlib.sha256(content).hexdigest():
            raise ValueError("learned drawer output hash does not match its declaration")
    report = json.loads(expected["task-report.json"].read_bytes())
    expected_report = {key: value for key, value in result.items() if key != "output_artifacts"}
    if report != expected_report or expected["task-report.json"].read_bytes() != (
        canonical_json(report) + b"\n"
    ):
        raise ValueError("learned drawer task report does not match the terminal result")
    evidence = validate_evidence_archive(
        expected["motion-policy-evidence.tar"],
        require_model_io=True,
    )
    if evidence["inference_count"] != result["inference_count"]:
        raise ValueError("learned drawer evidence inference count does not match the result")
    if evidence["manifest_sha256"] != result["evidence_manifest_sha256"]:
        raise ValueError("learned drawer evidence manifest does not match the result")
    return expected


def run_drawer_acceptance_arm(
    *,
    root: Path,
    request: dict[str, Any],
    runner: Path,
    isaac_python: Path,
    timeout_seconds: float,
    motion_source: str,
) -> dict[str, Any]:
    """Run and independently validate one learned or recorded drawer arm."""

    if not math.isfinite(timeout_seconds) or not 10 <= timeout_seconds <= 3_600:
        raise ValueError("Franka drawer acceptance timeout must be between 10 and 3600 seconds")
    request_path = root / "request.json"
    events_path = root / "events.jsonl"
    stdout_path = root / "stdout.log"
    stderr_path = root / "stderr.log"
    _write_json(request_path, request)
    events_path.touch(mode=0o600)
    command = [
        str(isaac_python),
        str(runner),
        "--request",
        str(request_path),
        "--events",
        str(events_path),
        "--headless",
    ]
    with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
        process = subprocess.Popen(
            command,
            cwd=root,
            stdin=subprocess.DEVNULL,
            stdout=stdout,
            stderr=stderr,
            start_new_session=True,
        )
        try:
            exit_code = process.wait(timeout=timeout_seconds)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGTERM)
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGKILL)
                process.wait(timeout=15)
            raise RuntimeError(f"Isaac {motion_source} drawer acceptance timed out")
    if exit_code != 0:
        raise RuntimeError(f"Isaac {motion_source} drawer runner exited with {exit_code}")
    validated = validate_events(read_events(events_path), motion_source=motion_source)
    outputs = validate_outputs(root, validated["controller_result"])
    return {
        **validated,
        "paths": {
            "request": request_path,
            "events": events_path,
            "stdout": stdout_path,
            "stderr": stderr_path,
            **outputs,
        },
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--isaac-python", type=Path, required=True)
    parser.add_argument(
        "--runner", type=Path, default=Path(__file__).with_name("franka_drawer.py")
    )
    parser.add_argument("--timeout-seconds", type=float, default=900)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, mode=0o700, exist_ok=False)
    manifest_path = args.output_dir / "acceptance.json"
    request = acceptance_request()
    stage_acceptance_world_inputs(args.output_dir, request)
    started_at = datetime.now(timezone.utc)
    evidence_paths = {"runner": args.runner}
    inventory = ""
    try:
        inventory = _gpu_inventory()
        validated = run_drawer_acceptance_arm(
            root=args.output_dir,
            request=request,
            runner=args.runner,
            isaac_python=args.isaac_python,
            timeout_seconds=args.timeout_seconds,
            motion_source="learned",
        )
        evidence_paths.update(validated.pop("paths"))
        manifest = {
            "status": "passed",
            "protocol_version": PROTOCOL_VERSION,
            "started_at": started_at.isoformat(),
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "gpu_inventory": inventory,
            **_available_hashes(evidence_paths),
            **validated,
        }
    except Exception as exc:
        manifest = {
            "status": "failed",
            "protocol_version": PROTOCOL_VERSION,
            "started_at": started_at.isoformat(),
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "gpu_inventory": inventory,
            "error": str(exc),
            **_available_hashes(evidence_paths),
        }
        _write_json(manifest_path, manifest)
        raise
    _write_json(manifest_path, manifest)
    print(json.dumps(manifest, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
