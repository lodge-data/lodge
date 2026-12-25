from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from pathlib import Path

import pytest

from integrations.isaac_sim.bridge_cli import RUNNER_OPTIONS
from integrations.isaac_sim.franka_drawer_contract import (
    LEARNED_TASK_TYPE,
    RECORDED_TASK_TYPE,
    opening_satisfies_goal,
    parse_franka_drawer_spec,
)
from integrations.isaac_sim.franka_drawer_runtime import (
    drawer_sample,
    requested_opening,
    require_supported_layout,
)
from integrations.isaac_sim.motion_policy_evidence import (
    FileEvidenceSink,
    canonical_json,
    write_evidence_archive,
    write_json_artifact,
)
from integrations.isaac_sim.validate_franka_learned_drawer import (
    DRAWER_ID,
    ROOT_ID,
    WORLD_SNAPSHOT_ID,
    run_drawer_acceptance_arm,
    validate_events,
    validate_outputs,
)


def _request(**parameter_overrides):
    return {
        "task_type": LEARNED_TASK_TYPE,
        "parameters": {
            "manipulator_role": "manipulator",
            "cabinet_role": "cabinet",
            "drawer_role": "drawer",
            "target_role": "target",
            **parameter_overrides,
        },
    }


def test_parses_bounded_learned_drawer_contract() -> None:
    spec = parse_franka_drawer_spec(
        _request(
            maximum_physics_steps=600,
            observation_interval_steps=5,
            goal_tolerance_m=0.02,
        )
    )

    assert spec.maximum_physics_steps == 600
    assert spec.observation_interval_steps == 5
    assert spec.goal_tolerance_m == 0.02
    assert spec.arm_position_tolerance_radians == 0.02
    assert spec.gripper_position_tolerance_m == 0.002
    assert spec.arm_target_limit_overshoot_radians == 2.0
    assert spec.gripper_target_limit_overshoot_m == 2.0


def test_bridge_registers_both_drawer_motion_sources_on_one_runner() -> None:
    assert RUNNER_OPTIONS[LEARNED_TASK_TYPE] == (
        "learned_drawer_runner",
        "--learned-drawer-runner",
        "franka_drawer.py",
    )
    assert RUNNER_OPTIONS[RECORDED_TASK_TYPE] == (
        "recorded_drawer_runner",
        "--recorded-drawer-runner",
        "franka_drawer.py",
    )


def test_task_type_selects_motion_source_without_changing_physical_contract() -> None:
    learned = parse_franka_drawer_spec(_request())
    recorded_request = _request()
    recorded_request["task_type"] = RECORDED_TASK_TYPE

    recorded = parse_franka_drawer_spec(recorded_request)

    assert learned.motion_source == "learned"
    assert recorded.motion_source == "recorded"
    assert learned.__dict__ | {"motion_source": "recorded"} == recorded.__dict__


def test_drawer_goal_band_stops_execution_before_the_policy_can_close_again() -> None:
    assert opening_satisfies_goal(opening_m=0.25, requested_m=0.3, tolerance_m=0.05)
    assert not opening_satisfies_goal(opening_m=0.249, requested_m=0.3, tolerance_m=0.05)


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"drawer_role": "cabinet"}, "roles must be distinct"),
        ({"maximum_physics_steps": 59}, "between 60 and 5000"),
        (
            {"maximum_physics_steps": 5000, "observation_interval_steps": 1},
            "sample schedule",
        ),
        ({"invented": True}, "unsupported fields"),
        ({"gripper_position_tolerance_m": 0.03}, "between 0 and 0.02"),
        ({"gripper_target_limit_overshoot_m": 2.1}, "between 0 and 2"),
        ({"arm_target_limit_overshoot_radians": 2.1}, "between 0 and 2"),
    ],
)
def test_rejects_ambiguous_or_unbounded_contract(overrides, message) -> None:
    with pytest.raises(ValueError, match=message):
        parse_franka_drawer_spec(_request(**overrides))


def test_accepts_only_the_governed_relative_layout() -> None:
    require_supported_layout(
        [2.0, 3.0, 0.0],
        [1.0, 0.0, 0.0, 0.0],
        [2.8, 3.0, 0.4],
        [1.0, 0.0, 0.0, 0.0],
    )

    with pytest.raises(ValueError, match="transform.*outside"):
        require_supported_layout(
            [2.0, 3.0, 0.0],
            [1.0, 0.0, 0.0, 0.0],
            [3.0, 3.0, 0.4],
            [1.0, 0.0, 0.0, 0.0],
        )
    with pytest.raises(ValueError, match="orientation.*outside"):
        require_supported_layout(
            [2.0, 3.0, 0.0],
            [0.0, 0.0, 0.0, 1.0],
            [2.8, 3.0, 0.4],
            [1.0, 0.0, 0.0, 0.0],
        )


def test_drawer_target_is_a_bounded_positive_axis_displacement() -> None:
    assert requested_opening([0.5, 0.0, 0.8], [0.2, 0.0, 0.8]) == pytest.approx(0.3)

    with pytest.raises(ValueError, match="opening axis"):
        requested_opening([0.5, 0.0, 0.8], [0.2, 0.1, 0.8])
    with pytest.raises(ValueError, match="between 0.1 m and 0.4 m"):
        requested_opening([0.5, 0.0, 0.8], [-0.1, 0.0, 0.8])


def test_drawer_observation_moves_toward_the_robot_on_the_trained_asset_axis() -> None:
    sample = drawer_sample(
        offset_seconds=0.5,
        initial_position_m=[0.5, 0.0, 0.8],
        orientation_xyzw=[0.0, 0.0, 0.0, 1.0],
        opening_m=0.3,
    )

    assert sample["position_m"] == pytest.approx([0.2, 0.0, 0.8])


def test_acceptance_requires_measured_outcome_metrics_and_raw_evidence() -> None:
    result = {
        "controller": "FrankaOpenDrawerPolicy",
        "motion_source": "learned",
        "world_snapshot": {"id": WORLD_SNAPSHOT_ID, "sha256": "a" * 64},
        "final_opening_m": 0.3,
        "goal_tolerance_m": 0.05,
        "inference_count": 300,
        "execution_metrics": {"goal_error_m": 0.0, "duration_seconds": 0.75},
        "output_artifacts": [
            {"name": "task-report.json"},
            {"name": "motion-policy-evidence.tar"},
        ],
    }
    events = [
        {"kind": "progress", "stage": "physics"},
        {
            "kind": "observation",
            "observation": {
                "entity_id": DRAWER_ID,
                "frame_entity_id": ROOT_ID,
                "position_m": [0.2, 0.0, 0.8],
                "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                "observed_at": datetime.now(timezone.utc).isoformat(),
                "confidence": 1.0,
            },
        },
        {"kind": "result", "result": result},
    ]

    validated = validate_events(events)

    assert validated["observation_count"] == 1
    assert validated["controller_result"] is result
    with pytest.raises(ValueError, match="no learned drawer progress"):
        validate_events(events[1:])


@pytest.mark.parametrize("timeout", [float("nan"), 9.9, 3600.1])
def test_acceptance_rejects_unbounded_runtime_before_starting_process(
    tmp_path: Path, timeout: float
) -> None:
    with pytest.raises(ValueError, match="between 10 and 3600"):
        run_drawer_acceptance_arm(
            root=tmp_path,
            request={},
            runner=tmp_path / "runner.py",
            isaac_python=tmp_path / "python",
            timeout_seconds=timeout,
            motion_source="learned",
        )


def test_acceptance_verifies_task_report_and_raw_inference_archive(tmp_path: Path) -> None:
    evidence = FileEvidenceSink(tmp_path / "motion-policy-evidence")
    evidence.record(
        {
            "sequence": 0,
            "observation_sha256": "a" * 64,
            "action_sha256": "b" * 64,
        },
        action_json=b'{"action":1}',
        model_input=b"raw-observation",
        model_output=b"raw-policy-action",
        recurrent_state=None,
    )
    result = {
        "controller": "FrankaOpenDrawerPolicy",
        "inference_count": 1,
        "evidence_manifest_sha256": evidence.manifest_sha256(),
    }
    outputs = [
        write_json_artifact(tmp_path, "task-report.json", result),
        write_evidence_archive(
            evidence.root,
            tmp_path / "outputs" / "motion-policy-evidence.tar",
        ),
    ]
    result["output_artifacts"] = outputs

    paths = validate_outputs(tmp_path, result)

    assert set(paths) == {"task-report.json", "motion-policy-evidence.tar"}
    result["evidence_manifest_sha256"] = "0" * 64
    report_content = (
        canonical_json({key: value for key, value in result.items() if key != "output_artifacts"})
        + b"\n"
    )
    paths["task-report.json"].write_bytes(report_content)
    outputs[0]["size_bytes"] = len(report_content)
    outputs[0]["sha256"] = hashlib.sha256(report_content).hexdigest()
    with pytest.raises(ValueError, match="evidence manifest does not match"):
        validate_outputs(tmp_path, result)

    (tmp_path / "outputs" / "motion-policy-evidence.tar").write_bytes(b"tampered")
    with pytest.raises(ValueError, match="does not match its declaration"):
        validate_outputs(tmp_path, result)
