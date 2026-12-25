#!/usr/bin/env python3
"""Run and attest the real Isaac Sim Franka drawer scenario."""

from __future__ import annotations

import argparse
import json
import math
import os
import signal
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from .acceptance_world_inputs import stage_acceptance_world_inputs
    from .validate_runtime import (
        ITEM_ID,
        RESOURCE_ID,
        ROOT_ID,
        _available_hashes,
        _gpu_inventory,
        _validate_observation,
        _write_json,
        read_events,
    )
except ImportError:
    from acceptance_world_inputs import stage_acceptance_world_inputs
    from validate_runtime import (
        ITEM_ID,
        RESOURCE_ID,
        ROOT_ID,
        _available_hashes,
        _gpu_inventory,
        _validate_observation,
        _write_json,
        read_events,
    )

PROTOCOL_VERSION = "lodge.external-task.v1"
DESTINATION_ID = "20000000-0000-4000-8000-000000000005"
INITIAL_ITEM_POSITION_M = (0.6, 0.0, 0.2)
TARGET_ITEM_POSITION_M = (0.37, 0.0, 0.2)


def acceptance_request() -> dict[str, Any]:
    return {
        "protocol_version": PROTOCOL_VERSION,
        "operation_run_id": "10000000-0000-4000-8000-000000000011",
        "task_type": "isaac.franka.open_drawer.v1",
        "world_snapshot": {
            "id": "10000000-0000-4000-8000-000000000012",
            "content_hash": "b" * 64,
            "captured_at": "2026-08-22T00:00:00+00:00",
            "site_model_id": "10000000-0000-4000-8000-000000000013",
        },
        "roles": {
            "manipulator": [
                {
                    "entity_id": RESOURCE_ID,
                    "name": "Isaac Franka arm",
                    "position_m": [0.0, 0.0, 0.0],
                    "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                    "geometry": {"kind": "box", "dimensions_m": [0.6, 0.6, 0.9]},
                }
            ],
            "articulation": [
                {
                    "entity_id": ITEM_ID,
                    "name": "Drawer handle proxy",
                    "position_m": list(INITIAL_ITEM_POSITION_M),
                    "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                    "geometry": {"kind": "box", "dimensions_m": [0.05, 0.05, 0.05]},
                }
            ],
            "target": [
                {
                    "entity_id": DESTINATION_ID,
                    "name": "Open drawer target",
                    "position_m": list(TARGET_ITEM_POSITION_M),
                    "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                    "geometry": {"kind": "box", "dimensions_m": [0.05, 0.05, 0.05]},
                }
            ],
        },
        "root_frame": {"entity_id": ROOT_ID, "name": "Drawer workcell"},
        "parameters": {
            "joint_lower_limit_m": -0.3,
            "joint_upper_limit_m": 0.0,
            "mass_kg": 0.25,
            "joint_damping": 1.0,
        },
    }


def validate_drawer_events(events: list[dict[str, Any]], *, tolerance_m: float) -> dict[str, Any]:
    errors = [event for event in events if event.get("kind") == "error"]
    results = [event for event in events if event.get("kind") == "result"]
    observations = [
        event.get("observation") for event in events if event.get("kind") == "observation"
    ]
    if errors:
        raise ValueError(f"Isaac emitted an error event: {errors[-1].get('error')}")
    if len(results) != 1 or events[-1] is not results[0]:
        raise ValueError("Isaac must emit exactly one terminal result as its final event")
    if not observations or not all(isinstance(row, dict) for row in observations):
        raise ValueError("Isaac emitted no valid drawer observations")
    for observation in observations:
        _validate_observation(observation)
    item_observations = [row for row in observations if str(row.get("entity_id")) == ITEM_ID]
    if not item_observations:
        raise ValueError("Isaac did not observe the drawer proxy")
    final_position = [float(value) for value in item_observations[-1]["position_m"]]
    error_m = math.dist(final_position, TARGET_ITEM_POSITION_M)
    if error_m > tolerance_m:
        raise ValueError(
            f"drawer finished {error_m:.4f}m from the open target; limit is {tolerance_m:.4f}m"
        )
    result = results[0].get("result")
    if not isinstance(result, dict) or result.get("controller") != "FrankaDrawerPull":
        raise ValueError("terminal result does not identify the Franka drawer controller")
    displacement = result.get("drawer_displacement_m")
    if not isinstance(displacement, (int, float)) or float(displacement) > -0.18:
        raise ValueError("drawer did not travel at least 18 cm toward its open limit")
    version = result.get("isaac_version")
    if not isinstance(version, list) or not version or not str(version[0]).startswith("6."):
        raise ValueError("runtime did not report an Isaac Sim 6.x version")
    return {
        "controller_result": result,
        "event_count": len(events),
        "observation_count": len(observations),
        "final_item_position_m": final_position,
        "position_error_m": error_m,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--isaac-python", type=Path, required=True)
    parser.add_argument(
        "--runner", type=Path, default=Path(__file__).with_name("franka_open_drawer.py")
    )
    parser.add_argument("--timeout-seconds", type=float, default=900)
    parser.add_argument("--position-tolerance-m", type=float, default=0.05)
    args = parser.parse_args()
    args.output_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    if any(args.output_dir.iterdir()):
        parser.error("output directory must be empty so evidence cannot be overwritten")

    request_path = args.output_dir / "request.json"
    events_path = args.output_dir / "events.jsonl"
    stdout_path = args.output_dir / "stdout.log"
    stderr_path = args.output_dir / "stderr.log"
    manifest_path = args.output_dir / "acceptance.json"
    request = acceptance_request()
    stage_acceptance_world_inputs(args.output_dir, request)
    _write_json(request_path, request)
    events_path.touch(mode=0o600)
    started_at = datetime.now(timezone.utc)
    evidence_paths = {
        "request": request_path,
        "events": events_path,
        "runner": args.runner,
        "stdout": stdout_path,
        "stderr": stderr_path,
    }
    inventory = ""
    try:
        inventory = _gpu_inventory()
        command = [
            str(args.isaac_python),
            str(args.runner),
            "--request",
            str(request_path),
            "--events",
            str(events_path),
            "--headless",
        ]
        with stdout_path.open("wb") as stdout, stderr_path.open("wb") as stderr:
            process = subprocess.Popen(
                command,
                cwd=args.output_dir,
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
                raise RuntimeError("Isaac drawer acceptance timed out")
        if exit_code != 0:
            raise RuntimeError(f"Isaac drawer runner exited with {exit_code}")
        validated = validate_drawer_events(
            read_events(events_path), tolerance_m=args.position_tolerance_m
        )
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
