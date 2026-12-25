from __future__ import annotations

import pytest

from integrations.isaac_sim.franka_drawer_comparison import (
    COMPARISON_MANIFEST_SCHEMA,
    comparison_control_from_manifest,
)
from integrations.isaac_sim.validate_franka_drawer_pair import validate_pair


def _run(*, source: str, control_hash: str = "a" * 64, count: int = 2):
    evidence_hash = "b" * 64
    manifest = {
        "schema": COMPARISON_MANIFEST_SCHEMA,
        "task_contract": {"value": control_hash},
        "initial_state": {},
        "world_materialization": {},
        "physics_contract": {},
        "collision_contract": {},
        "sensor_contract": {},
        "timing_contract": {},
        "safety_contract": {},
        "acceptance_contract": {},
    }
    result = {
        "operation_run_id": (
            "11111111-1111-4111-8111-111111111111"
            if source == "learned"
            else "22222222-2222-4222-8222-222222222222"
        ),
        "world_snapshot": {"id": "snapshot", "sha256": "c" * 64},
        "comparison_control": comparison_control_from_manifest(manifest),
        "comparison_control_manifest": manifest,
        "policy": {
            "name": source,
            "configuration_sha256": evidence_hash if source == "recorded" else "d" * 64,
        },
        "execution_metrics": {"goal_error_m": 0.01, "duration_seconds": 0.75},
        "final_opening_m": 0.29,
        "evidence_manifest_sha256": evidence_hash,
        "inference_count": count,
    }
    return {"controller_result": result}


def test_pair_requires_identical_control_and_recording_lineage() -> None:
    pair = validate_pair(_run(source="learned"), _run(source="recorded"))

    assert pair["schema"] == "lodge.franka-drawer-paired-acceptance.v1"
    assert pair["learned"]["evidence_manifest_sha256"] == pair["recorded"]["policy"][
        "configuration_sha256"
    ]


def test_pair_rejects_changed_control_dimension() -> None:
    with pytest.raises(ValueError, match="controlled experiment dimension"):
        validate_pair(
            _run(source="learned"),
            _run(source="recorded", control_hash="e" * 64),
        )


def test_pair_rejects_a_different_action_count() -> None:
    with pytest.raises(ValueError, match="same action count"):
        validate_pair(_run(source="learned"), _run(source="recorded", count=1))
