#!/usr/bin/env python3
"""Run a controlled learned-versus-recorded Franka drawer experiment."""

from __future__ import annotations

import argparse
import hashlib
import json
import shutil
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from .acceptance_world_inputs import stage_acceptance_world_inputs
    from .franka_drawer_comparison import comparison_control_from_manifest
    from .franka_drawer_contract import RECORDED_TASK_TYPE
    from .motion_policy_evidence import canonical_json
    from .recorded_motion_policy import (
        RECORDED_MOTION_INPUT,
        recorded_motion_from_evidence_archive,
    )
    from .validate_franka_learned_drawer import (
        acceptance_request,
        run_drawer_acceptance_arm,
    )
    from .validate_runtime import _available_hashes, _gpu_inventory, _write_json
except ImportError:
    from acceptance_world_inputs import stage_acceptance_world_inputs
    from franka_drawer_comparison import comparison_control_from_manifest
    from franka_drawer_contract import RECORDED_TASK_TYPE
    from motion_policy_evidence import canonical_json
    from recorded_motion_policy import RECORDED_MOTION_INPUT, recorded_motion_from_evidence_archive
    from validate_franka_learned_drawer import (
        acceptance_request,
        run_drawer_acceptance_arm,
    )
    from validate_runtime import _available_hashes, _gpu_inventory, _write_json

RECORDED_OPERATION_RUN_ID = "30000000-0000-4000-8000-000000000009"
RECORDED_FILE_ID = "30000000-0000-4000-8000-000000000010"
PAIR_SCHEMA = "lodge.franka-drawer-paired-acceptance.v1"


def _stage_recorded_run(
    *,
    learned_root: Path,
    recorded_root: Path,
    learned_request: dict[str, Any],
    learned_result: dict[str, Any],
) -> dict[str, Any]:
    recorded_root.mkdir(mode=0o700)
    inputs = recorded_root / "inputs"
    inputs.mkdir(mode=0o700)
    for name in ("world_snapshot.json", "world_assets.tar"):
        shutil.copyfile(learned_root / "inputs" / name, inputs / name)
    trajectory = recorded_motion_from_evidence_archive(
        learned_root / "outputs" / "motion-policy-evidence.tar"
    )
    if trajectory["source_evidence_manifest_sha256"] != learned_result.get(
        "evidence_manifest_sha256"
    ):
        raise ValueError("recorded trajectory lost its learned evidence provenance")
    content = canonical_json(trajectory) + b"\n"
    (inputs / RECORDED_MOTION_INPUT).write_bytes(content)
    request = json.loads(canonical_json(learned_request))
    request["operation_run_id"] = RECORDED_OPERATION_RUN_ID
    request["task_type"] = RECORDED_TASK_TYPE
    request["input_artifacts"].append(
        {
            "name": RECORDED_MOTION_INPUT,
            "path": f"inputs/{RECORDED_MOTION_INPUT}",
            "file_id": RECORDED_FILE_ID,
            "filename": RECORDED_MOTION_INPUT,
            "content_type": "application/vnd.lodge.recorded-joint-motion+json",
            "size_bytes": len(content),
            "sha256": hashlib.sha256(content).hexdigest(),
        }
    )
    return request


def validate_pair(learned: dict[str, Any], recorded: dict[str, Any]) -> dict[str, Any]:
    learned_result = learned["controller_result"]
    recorded_result = recorded["controller_result"]
    if learned_result["world_snapshot"] != recorded_result["world_snapshot"]:
        raise ValueError("paired drawer runs did not use one identical immutable snapshot")
    learned_manifest = learned_result.get("comparison_control_manifest")
    recorded_manifest = recorded_result.get("comparison_control_manifest")
    learned_control = comparison_control_from_manifest(learned_manifest)
    recorded_control = comparison_control_from_manifest(recorded_manifest)
    if learned_control != learned_result.get("comparison_control") or recorded_control != (
        recorded_result.get("comparison_control")
    ):
        raise ValueError("paired drawer control hash does not match its inspectable manifest")
    if learned_manifest != recorded_manifest or learned_control != recorded_control:
        raise ValueError("paired drawer runs changed a controlled experiment dimension")
    if recorded_result.get("policy", {}).get("configuration_sha256") != learned_result.get(
        "evidence_manifest_sha256"
    ):
        raise ValueError("recorded drawer policy is not bound to the learned evidence manifest")
    if recorded_result.get("inference_count") != learned_result.get("inference_count"):
        raise ValueError("paired drawer runs did not execute the same action count")
    return {
        "schema": PAIR_SCHEMA,
        "world_snapshot": learned_result["world_snapshot"],
        "comparison_control": learned_result["comparison_control"],
        "learned": {
            "operation_run_id": learned_result["operation_run_id"],
            "policy": learned_result["policy"],
            "execution_metrics": learned_result["execution_metrics"],
            "final_opening_m": learned_result["final_opening_m"],
            "evidence_manifest_sha256": learned_result["evidence_manifest_sha256"],
        },
        "recorded": {
            "operation_run_id": recorded_result["operation_run_id"],
            "policy": recorded_result["policy"],
            "execution_metrics": recorded_result["execution_metrics"],
            "final_opening_m": recorded_result["final_opening_m"],
            "evidence_manifest_sha256": recorded_result["evidence_manifest_sha256"],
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
    learned_root = args.output_dir / "learned"
    learned_root.mkdir(mode=0o700)
    learned_request = acceptance_request()
    stage_acceptance_world_inputs(learned_root, learned_request)
    started_at = datetime.now(timezone.utc)
    manifest_path = args.output_dir / "paired-acceptance.json"
    evidence_paths: dict[str, Path] = {"runner": args.runner}
    inventory = ""
    try:
        inventory = _gpu_inventory()
        learned = run_drawer_acceptance_arm(
            root=learned_root,
            request=learned_request,
            runner=args.runner,
            isaac_python=args.isaac_python,
            timeout_seconds=args.timeout_seconds,
            motion_source="learned",
        )
        evidence_paths.update({f"learned_{key}": value for key, value in learned["paths"].items()})
        recorded_root = args.output_dir / "recorded"
        recorded_request = _stage_recorded_run(
            learned_root=learned_root,
            recorded_root=recorded_root,
            learned_request=learned_request,
            learned_result=learned["controller_result"],
        )
        recorded = run_drawer_acceptance_arm(
            root=recorded_root,
            request=recorded_request,
            runner=args.runner,
            isaac_python=args.isaac_python,
            timeout_seconds=args.timeout_seconds,
            motion_source="recorded",
        )
        evidence_paths.update(
            {f"recorded_{key}": value for key, value in recorded["paths"].items()}
        )
        pair = validate_pair(learned, recorded)
        manifest = {
            "status": "passed",
            "started_at": started_at.isoformat(),
            "completed_at": datetime.now(timezone.utc).isoformat(),
            "gpu_inventory": inventory,
            **_available_hashes(evidence_paths),
            **pair,
        }
    except Exception as exc:
        manifest = {
            "status": "failed",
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
