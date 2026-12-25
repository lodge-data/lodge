from __future__ import annotations

import hashlib
import io
import json
import tarfile
from pathlib import Path

import pytest

from integrations.isaac_sim.bridge_cli import RUNNER_OPTIONS
from integrations.isaac_sim.h1_navigate import _frame
from integrations.isaac_sim.h1_navigation_contract import (
    TASK_TYPE,
    parse_h1_navigation_spec,
)
from integrations.isaac_sim.h1_pose_alignment import (
    pose_alignment,
    quaternion_multiply_xyzw,
)
from integrations.isaac_sim.h1_trajectory import (
    append_trajectory_sample,
    robot_pose,
    trajectory_sample,
)
from integrations.isaac_sim.motion_policy_evidence import (
    FileEvidenceSink,
    validate_evidence_archive,
    write_evidence_archive,
    write_json_artifact,
)


def _request(**parameters: object) -> dict[str, object]:
    return {
        "task_type": TASK_TYPE,
        "parameters": {
            "mobile_resource_role": "walker",
            "destination_role": "goal",
            **parameters,
        },
    }


def test_navigation_spec_binds_custom_ontology_roles_and_bounded_defaults() -> None:
    spec = parse_h1_navigation_spec(_request())

    assert spec.mobile_resource_role == "walker"
    assert spec.destination_role == "goal"
    assert spec.spawn_offset_m == (0.0, 0.0, 1.05)
    assert spec.goal_offset_m == (0.0, 0.0, 0.0)
    assert spec.maximum_physics_steps == 2400
    assert spec.observation_interval_steps == 20
    assert spec.position_tolerance_m == 0.2
    assert spec.additional_path_clearance_m == 0.1
    assert spec.minimum_progress_m == 0.01
    assert spec.stalled_observation_limit == 40
    assert spec.maximum_replans == 2


def test_bridge_registers_the_h1_navigation_runner() -> None:
    assert RUNNER_OPTIONS[TASK_TYPE] == (
        "h1_navigate_runner",
        "--h1-navigate-runner",
        "h1_navigate.py",
    )


@pytest.mark.parametrize(
    ("parameters", "message"),
    [
        ({"destination_role": "walker"}, "roles must be distinct"),
        ({"maximum_physics_steps": 59}, "between 60 and 20000"),
        ({"observation_interval_steps": 2401}, "between 1 and 2400"),
        ({"position_tolerance_m": float("nan")}, "must be finite"),
        ({"additional_path_clearance_m": 0.0}, "between 0.01 and 2.0"),
        ({"additional_path_clearance_m": 2.1}, "between 0.01 and 2.0"),
        ({"minimum_progress_m": 0.0}, "between 0.001 and 0.5"),
        ({"stalled_observation_limit": 1}, "between 2 and 1000"),
        ({"maximum_replans": 11}, "between 0 and 10"),
        (
            {"maximum_physics_steps": 20_000, "observation_interval_steps": 1},
            "sample schedule exceeds",
        ),
        ({"unreviewed_switch": True}, "unsupported fields"),
    ],
)
def test_navigation_spec_rejects_ambiguous_or_unbounded_parameters(
    parameters: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        parse_h1_navigation_spec(_request(**parameters))


def test_navigation_frame_normalizes_ontology_xyzw_orientation() -> None:
    position, orientation = _frame(
        {
            "frame": {
                "position_m": [1, 2, 3],
                "orientation_quaternion_xyzw": [0, 0, 2, 2],
            }
        },
        label="resource",
    )

    assert position == [1.0, 2.0, 3.0]
    assert orientation == pytest.approx([0.0, 0.0, 2**-0.5, 2**-0.5])


def test_robot_pose_uses_the_articulation_pose_not_the_outer_usd_prim() -> None:
    class _Array:
        def __init__(self, value: list[list[float]]) -> None:
            self.value = value

        def numpy(self):
            return self

        def tolist(self) -> list[list[float]]:
            return self.value

    class _Robot:
        def get_world_poses(self):
            return _Array([[0.8, -0.02, 0.88]]), _Array([[2.0, 0.0, 0.0, 0.0]])

    position, orientation = robot_pose(_Robot())

    assert position == [0.8, -0.02, 0.88]
    assert orientation == [0.0, 0.0, 0.0, 1.0]


def test_trajectory_samples_replace_the_same_simulation_instant() -> None:
    samples = [{"offset_seconds": 0.0, "position_m": [0.0, 0.0, 0.0]}]

    append_trajectory_sample(
        samples,
        {"offset_seconds": 0.0, "position_m": [0.1, 0.0, 0.0]},
    )
    append_trajectory_sample(
        samples,
        {"offset_seconds": 0.1, "position_m": [0.2, 0.0, 0.0]},
    )

    assert samples == [
        {"offset_seconds": 0.0, "position_m": [0.1, 0.0, 0.0]},
        {"offset_seconds": 0.1, "position_m": [0.2, 0.0, 0.0]},
    ]


def test_planar_trajectory_keeps_the_governed_support_plane() -> None:
    class _Robot:
        def get_world_poses(self):
            return [[2.0, 3.0, 0.82]], [[1.0, 0.0, 0.0, 0.0]]

    sample = trajectory_sample(
        _Robot(),
        offset_seconds=0.2,
        position_offset_m=[-1.0, -1.0, -1.04],
        support_plane_z_m=0.0,
        orientation_alignment_xyzw=[0.0, 0.0, 0.0, 1.0],
    )

    assert sample["position_m"] == [1.0, 2.0, 0.0]


def test_pose_alignment_preserves_canonical_origin_and_orientation() -> None:
    measured_orientation = [0.0, 0.0, 2**-0.5, 2**-0.5]
    canonical_orientation = [0.0, 0.0, 0.0, 1.0]

    position_offset, orientation_alignment = pose_alignment(
        [0.0, 0.0, 0.88],
        measured_orientation,
        [0.0, 0.0, 0.0],
        canonical_orientation,
    )

    assert position_offset == [0.0, 0.0, -0.88]
    assert quaternion_multiply_xyzw(
        orientation_alignment,
        measured_orientation,
    ) == pytest.approx(canonical_orientation)


def test_evidence_archive_preserves_exact_policy_io_and_is_reproducible(
    tmp_path: Path,
) -> None:
    source = tmp_path / "evidence"
    sink = FileEvidenceSink(source)
    evidence = {"sequence": 0, "observation_sha256": "a" * 64}
    sink.record(
        evidence,
        action_json=b'{"target":1}',
        model_input=b"exact-input",
        model_output=b"exact-output",
        recurrent_state=None,
    )
    first = write_evidence_archive(source, tmp_path / "first.tar")
    second = write_evidence_archive(source, tmp_path / "second.tar")

    assert first["sha256"] == second["sha256"]
    with tarfile.open(fileobj=io.BytesIO((tmp_path / "first.tar").read_bytes())) as archive:
        assert sorted(archive.getnames()) == [
            "steps/000000/action.json",
            "steps/000000/evidence.json",
            "steps/000000/model_input.bin",
            "steps/000000/model_output.bin",
        ]
        assert archive.extractfile("steps/000000/model_input.bin").read() == b"exact-input"
        record = json.load(archive.extractfile("steps/000000/evidence.json"))
    assert record["artifacts"]["model_output.bin"] == {
        "bytes": 12,
        "sha256": hashlib.sha256(b"exact-output").hexdigest(),
    }
    validated = validate_evidence_archive(tmp_path / "first.tar", require_model_io=True)
    assert validated["inference_count"] == 1
    assert validated["manifest_sha256"] == sink.manifest_sha256()


def test_evidence_sink_rejects_a_step_before_exceeding_its_byte_budget(tmp_path: Path) -> None:
    sink = FileEvidenceSink(tmp_path / "evidence", maximum_bytes=10)

    with pytest.raises(ValueError, match="exceeds its byte limit"):
        sink.record(
            {"sequence": 0},
            action_json=b"too-large",
            model_input=None,
            model_output=None,
            recurrent_state=None,
        )

    assert not (tmp_path / "evidence" / "steps" / "000000").exists()


def test_evidence_validator_requires_raw_model_io_when_requested(tmp_path: Path) -> None:
    source = tmp_path / "evidence"
    sink = FileEvidenceSink(source)
    sink.record(
        {"sequence": 0},
        action_json=b'{"target":1}',
        model_input=None,
        model_output=None,
        recurrent_state=None,
    )
    archive = tmp_path / "evidence.tar"
    write_evidence_archive(source, archive)

    with pytest.raises(ValueError, match="missing raw model input or output"):
        validate_evidence_archive(archive, require_model_io=True)


def test_task_report_artifact_declares_the_exact_written_bytes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)

    declaration = write_json_artifact(tmp_path, "task-report.json", {"complete": True})
    content = (tmp_path / "outputs" / "task-report.json").read_bytes()

    assert declaration == {
        "name": "task-report.json",
        "path": "outputs/task-report.json",
        "filename": "task-report.json",
        "content_type": "application/json",
        "size_bytes": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
    }

    with pytest.raises(ValueError, match="artifact name is invalid"):
        write_json_artifact(tmp_path, "../escaped.json", {"complete": False})
    assert not (tmp_path / "escaped.json").exists()
