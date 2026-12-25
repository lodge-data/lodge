#!/usr/bin/env python3
"""Run and attest the real Isaac Sim Franka acceptance scenario."""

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
    from .acceptance_active_viewpoint import validate_sensor_fleet
    from .acceptance_evaluator_world import (
        evaluator_environment,
        stage_acceptance_evaluator_world,
        validate_evaluator_attestation,
        validate_hidden_environment_observation,
        validate_hidden_item_observation,
        validate_pre_action_replan,
    )
    from .acceptance_observation import validate_observation
    from .acceptance_request import (
        EXPECTED_ITEM_POSITION_M,
        ITEM_ID,
        OBSERVER_ID,
        PROTOCOL_VERSION,
        RESOURCE_ID,
        ROOT_ID,
        SECONDARY_OBSERVER_ID,
        acceptance_identity_models,
        acceptance_measurement_models,
        acceptance_request,
    )
    from .acceptance_world_inputs import (
        ENVIRONMENT_ID,
        MESH_ENVIRONMENT_ID,
        stage_acceptance_world_inputs,
    )
except ImportError:
    from acceptance_active_viewpoint import validate_sensor_fleet
    from acceptance_evaluator_world import (
        evaluator_environment,
        stage_acceptance_evaluator_world,
        validate_evaluator_attestation,
        validate_hidden_environment_observation,
        validate_hidden_item_observation,
        validate_pre_action_replan,
    )
    from acceptance_observation import validate_observation
    from acceptance_request import (  # type: ignore[no-redef]
        EXPECTED_ITEM_POSITION_M,
        ITEM_ID,
        OBSERVER_ID,
        PROTOCOL_VERSION,
        RESOURCE_ID,
        ROOT_ID,
        SECONDARY_OBSERVER_ID,
        acceptance_identity_models,
        acceptance_measurement_models,
        acceptance_request,
    )
    from acceptance_world_inputs import (
        ENVIRONMENT_ID,
        MESH_ENVIRONMENT_ID,
        stage_acceptance_world_inputs,
    )

MAX_EVENT_BYTES = 256 * 1024
MAX_EVENTS = 100_001


def expected_item_resting_position(request: dict[str, Any]) -> tuple[float, float, float]:
    roles = request.get("roles")
    if not isinstance(roles, dict):
        raise ValueError("acceptance request has no roles")
    payload = roles.get("payload")
    destinations = roles.get("destination")
    if (
        not isinstance(payload, list)
        or len(payload) != 1
        or not isinstance(destinations, list)
        or len(destinations) != 1
    ):
        raise ValueError("acceptance request has no item or destination")
    item = payload[0]
    destination = destinations[0]
    position = destination.get("position_m")
    item_geometry = item.get("geometry")
    destination_geometry = destination.get("geometry")
    item_dimensions = item_geometry.get("dimensions_m") if isinstance(item_geometry, dict) else None
    destination_dimensions = (
        destination_geometry.get("dimensions_m") if isinstance(destination_geometry, dict) else None
    )
    if not isinstance(position, list) or len(position) != 3:
        raise ValueError("acceptance destination has no three-dimensional position")
    if not isinstance(item_dimensions, list) or len(item_dimensions) != 3:
        raise ValueError("acceptance item has no three-dimensional geometry")
    if not isinstance(destination_dimensions, list) or len(destination_dimensions) != 3:
        raise ValueError("acceptance destination has no three-dimensional geometry")
    return (
        float(position[0]),
        float(position[1]),
        float(position[2]) + float(destination_dimensions[2]) / 2 + float(item_dimensions[2]) / 2,
    )


def read_events(path: Path) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    with path.open("rb") as source:
        for line_number, line in enumerate(source, start=1):
            if line_number > MAX_EVENTS:
                raise ValueError(f"Isaac emitted more than {MAX_EVENTS} events")
            if len(line) > MAX_EVENT_BYTES:
                raise ValueError(f"event line {line_number} exceeds {MAX_EVENT_BYTES} bytes")
            try:
                event = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"event line {line_number} is not valid JSON") from exc
            if not isinstance(event, dict):
                raise ValueError(f"event line {line_number} must be an object")
            events.append(event)
    if not events:
        raise ValueError("Isaac emitted no events")
    return events


def validate_events(
    events: list[dict[str, Any]],
    *,
    tolerance_m: float,
    expected_item_position_m: tuple[float, float, float] = EXPECTED_ITEM_POSITION_M,
    request: dict[str, Any] | None = None,
    active_perception: bool = True,
    sensor_target_entity_id: str = ENVIRONMENT_ID,
    require_payload_success: bool = True,
) -> dict[str, Any]:
    request = request or acceptance_request(active_perception=active_perception)
    supported_kinds = {"progress", "observation", "result", "error"}
    unknown_kinds = [
        event.get("kind") for event in events if event.get("kind") not in supported_kinds
    ]
    if unknown_kinds:
        raise ValueError(f"Isaac emitted unsupported event kinds: {unknown_kinds}")
    errors = [event for event in events if event.get("kind") == "error"]
    results = [event for event in events if event.get("kind") == "result"]
    observations = [
        event.get("observation") for event in events if event.get("kind") == "observation"
    ]
    if errors:
        raise ValueError(f"Isaac emitted an error event: {errors[-1].get('error')}")
    if not any(event.get("kind") == "progress" for event in events):
        raise ValueError("Isaac emitted no controller progress")
    if len(results) != 1 or events[-1] is not results[0]:
        raise ValueError("Isaac must emit exactly one terminal result as its final event")
    if not observations or not all(isinstance(row, dict) for row in observations):
        raise ValueError("Isaac emitted no valid pose observations")
    for observation in observations:
        validate_observation(
            observation,
            allowed_entity_ids={
                RESOURCE_ID,
                ITEM_ID,
                ENVIRONMENT_ID,
                MESH_ENVIRONMENT_ID,
                OBSERVER_ID,
                SECONDARY_OBSERVER_ID,
            },
            root_entity_id=ROOT_ID,
            sensor_target_entity_id=sensor_target_entity_id,
            observer_entity_ids={OBSERVER_ID, SECONDARY_OBSERVER_ID},
        )
    observed_entities = {str(row.get("entity_id")) for row in observations}
    required_entities = {RESOURCE_ID, ITEM_ID}
    if active_perception and sensor_target_entity_id == ENVIRONMENT_ID:
        required_entities.add(ENVIRONMENT_ID)
    if not required_entities.issubset(observed_entities):
        raise ValueError("Isaac did not observe every required runtime entity")
    target_rows = [
        row
        for row in observations
        if row.get("observer_entity_id") in {OBSERVER_ID, SECONDARY_OBSERVER_ID}
        and (
            row.get("entity_id") == sensor_target_entity_id
            or sensor_target_entity_id
            in {
                candidate.get("entity_id")
                for candidate in row.get("identity_candidates", [])
                if isinstance(candidate, dict)
            }
        )
    ]
    if not active_perception and target_rows:
        raise ValueError("fixed-view baseline unexpectedly observed the hidden target")
    if MESH_ENVIRONMENT_ID in observed_entities:
        raise ValueError("Isaac observed an environment entity outside the configured sensor range")
    item_observations = [row for row in observations if str(row.get("entity_id")) == ITEM_ID]
    final_position = item_observations[-1].get("position_m")
    if not isinstance(final_position, list) or len(final_position) != 3:
        raise ValueError("final payload observation has no three-dimensional pose")
    coordinates = [float(value) for value in final_position]
    if not all(math.isfinite(value) for value in coordinates):
        raise ValueError("final payload observation contains a non-finite coordinate")
    error_m = math.dist(coordinates, expected_item_position_m)
    if require_payload_success and error_m > tolerance_m:
        raise ValueError(
            f"payload finished {error_m:.4f}m from the expected target; limit is {tolerance_m:.4f}m"
        )
    result = results[0].get("result")
    if not isinstance(result, dict) or result.get("controller") != "FrankaPickPlace":
        raise ValueError("terminal result does not identify the FrankaPickPlace controller")
    version = result.get("isaac_version")
    if not isinstance(version, list) or not version or not str(version[0]).startswith("6."):
        raise ValueError("runtime did not report an Isaac Sim 6.x version")
    frames = result.get("frames")
    if not isinstance(frames, int) or frames <= 0:
        raise ValueError("terminal result does not contain a positive frame count")
    if result.get("physics_device") != "cpu" or result.get("gpu_dynamics") is not False:
        raise ValueError("runtime did not report the reviewed Isaac physics configuration")
    if result.get("headless") is not True:
        raise ValueError("runtime acceptance must execute headlessly")
    _validate_world_stage(result.get("world_scene"))
    expected_measurement_models = acceptance_measurement_models(request)
    expected_identity_models = acceptance_identity_models(request)
    if active_perception and sensor_target_entity_id == ENVIRONMENT_ID:
        validate_hidden_environment_observation(
            observations,
            expected_measurement_models,
        )
    if active_perception and sensor_target_entity_id == ITEM_ID:
        validate_hidden_item_observation(observations, expected_measurement_models)
    if sensor_target_entity_id == ITEM_ID:
        validate_pre_action_replan(result, active_perception=active_perception)
    validate_sensor_fleet(
        result.get("line_of_sight_sensor"),
        observations,
        observer_ids=(OBSERVER_ID, SECONDARY_OBSERVER_ID),
        target_id=sensor_target_entity_id,
        expected_measurement_models=expected_measurement_models,
        expected_identity_models=expected_identity_models,
        active_perception=active_perception,
    )
    return {
        "controller_result": result,
        "event_count": len(events),
        "observation_count": len(observations),
        "final_item_position_m": coordinates,
        "position_error_m": error_m,
    }


def _validate_world_stage(value: object) -> None:
    if not isinstance(value, dict):
        raise ValueError("runtime did not report the instantiated world scene")
    entities = value.get("instantiated_entities")
    if not isinstance(entities, list) or {
        entity.get("entity_id") for entity in entities if isinstance(entity, dict)
    } != {ENVIRONMENT_ID, MESH_ENVIRONMENT_ID}:
        raise ValueError("runtime did not instantiate the non-role environment entity")
    if value.get("site_model_prim_path") != "/World/LodgeWorld/ObservedSiteModel":
        raise ValueError("runtime did not instantiate the observed site model")
    collider_count = value.get("static_collider_count")
    if not isinstance(collider_count, int) or collider_count < 2:
        raise ValueError("runtime did not instantiate static environment collision")


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _gpu_inventory() -> str:
    command = [
        "nvidia-smi",
        "--query-gpu=uuid,name,driver_version,memory.total",
        "--format=csv,noheader,nounits",
    ]
    try:
        completed = subprocess.run(command, check=True, capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"nvidia-smi inventory failed: {exc}") from exc
    inventory = completed.stdout.strip()
    if not inventory:
        raise RuntimeError("nvidia-smi reported no GPU")
    return inventory


def _source_revision() -> str:
    repository = Path(__file__).resolve().parents[2]
    status = subprocess.run(
        ["git", "-C", str(repository), "status", "--porcelain"],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    )
    if status.stdout.strip():
        raise RuntimeError("Isaac acceptance requires a clean source checkout")
    revision = subprocess.run(
        ["git", "-C", str(repository), "rev-parse", "HEAD"],
        check=True,
        capture_output=True,
        text=True,
        timeout=10,
    ).stdout.strip()
    if len(revision) != 40:
        raise RuntimeError("Isaac acceptance could not resolve the source revision")
    return revision


def _write_json(path: Path, payload: dict[str, Any]) -> None:
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def _available_hashes(paths: dict[str, Path]) -> dict[str, str]:
    return {f"{label}_sha256": _sha256(path) for label, path in paths.items() if path.is_file()}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", type=Path, required=True)
    parser.add_argument("--isaac-python", type=Path, default=Path("/isaac-sim/python.sh"))
    parser.add_argument(
        "--runner",
        type=Path,
        default=Path(__file__).with_name("franka_pick_place.py"),
    )
    parser.add_argument(
        "--evaluation-target",
        choices=("environment", "payload-replan"),
        default="environment",
    )
    parser.add_argument("--timeout-seconds", type=float, default=900)
    parser.add_argument("--position-tolerance-m", type=float, default=0.05)
    parser.add_argument(
        "--perception-mode",
        choices=("active", "fixed"),
        default="active",
        help="Run belief-planned observer motion or a fixed-view baseline.",
    )
    args = parser.parse_args()
    if args.timeout_seconds <= 0 or args.position_tolerance_m <= 0:
        parser.error("timeout and position tolerance must be positive")
    args.output_dir.mkdir(parents=True, mode=0o700, exist_ok=True)
    if any(args.output_dir.iterdir()):
        parser.error("output directory must be empty so evidence cannot be overwritten")
    args.output_dir.chmod(0o700)

    request_path = args.output_dir / "request.json"
    events_path = args.output_dir / "events.jsonl"
    stdout_path = args.output_dir / "stdout.log"
    stderr_path = args.output_dir / "stderr.log"
    manifest_path = args.output_dir / "acceptance.json"
    active_perception = args.perception_mode == "active"
    replan_evaluation = args.evaluation_target == "payload-replan"
    request = acceptance_request(
        active_perception=active_perception,
        evidence_informed_replan=replan_evaluation,
    )
    stage_acceptance_world_inputs(args.output_dir, request)
    evaluator_path, evaluator_hash = stage_acceptance_evaluator_world(args.output_dir)
    _write_json(request_path, request)
    events_path.touch(mode=0o600)
    started_at = datetime.now(timezone.utc)
    evidence_paths = {
        "request": request_path,
        "events": events_path,
        "runner": args.runner,
        "stdout": stdout_path,
        "stderr": stderr_path,
        "task_report": args.output_dir / "outputs" / "task-report.json",
        "evaluator_world": evaluator_path,
    }
    gpu_inventory = ""
    source_revision = ""
    belief_snapshot_hash = request["world_snapshot"]["content_hash"]
    world_assets_hash = next(
        item["sha256"]
        for item in request["input_artifacts"]
        if item["source_kind"] == "spatial_world_assets"
    )
    sensor_configuration = request["parameters"]["line_of_sight_sensor"]
    try:
        source_revision = _source_revision()
        gpu_inventory = _gpu_inventory()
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
                env=evaluator_environment(evaluator_path, evaluator_hash),
                start_new_session=True,
            )
            try:
                exit_code = process.wait(timeout=args.timeout_seconds)
            except subprocess.TimeoutExpired:
                os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=15)
                except subprocess.TimeoutExpired:
                    os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)
                raise RuntimeError(f"Isaac acceptance exceeded {args.timeout_seconds:g} seconds")
        if exit_code != 0:
            raise RuntimeError(
                f"Isaac runner exited with {exit_code}; inspect {stdout_path} and {stderr_path}"
            )
        validated = validate_events(
            read_events(events_path),
            tolerance_m=args.position_tolerance_m,
            expected_item_position_m=expected_item_resting_position(request),
            request=request,
            active_perception=active_perception,
            sensor_target_entity_id=ITEM_ID if replan_evaluation else ENVIRONMENT_ID,
            require_payload_success=not (replan_evaluation and not active_perception),
        )
        validate_evaluator_attestation(validated["controller_result"], evaluator_hash)
        output_declarations = validated["controller_result"].get("output_artifacts")
        report_path = evidence_paths["task_report"]
        if (
            not isinstance(output_declarations, list)
            or len(output_declarations) != 1
            or output_declarations[0].get("path") != "outputs/task-report.json"
            or not report_path.is_file()
            or _sha256(report_path) != output_declarations[0].get("sha256")
        ):
            raise ValueError("Franka task report output failed verification")
        manifest = {
            "status": "passed",
            "protocol_version": PROTOCOL_VERSION,
            "started_at": started_at.isoformat(),
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "gpu_inventory": gpu_inventory,
            "source_revision": source_revision,
            "belief_snapshot_sha256": belief_snapshot_hash,
            "world_assets_sha256": world_assets_hash,
            "sensor_configuration": sensor_configuration,
            "perception_mode": args.perception_mode,
            "evaluation_target": args.evaluation_target,
            "random_seed": None,
            **_available_hashes(evidence_paths),
            **validated,
        }
    except Exception as exc:
        manifest = {
            "status": "failed",
            "protocol_version": PROTOCOL_VERSION,
            "started_at": started_at.isoformat(),
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "gpu_inventory": gpu_inventory,
            "source_revision": source_revision,
            "belief_snapshot_sha256": belief_snapshot_hash,
            "world_assets_sha256": world_assets_hash,
            "sensor_configuration": sensor_configuration,
            "perception_mode": args.perception_mode,
            "evaluation_target": args.evaluation_target,
            "random_seed": None,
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
