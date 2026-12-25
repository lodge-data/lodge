from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from integrations.isaac_sim.motion_policy_evidence import (
    FileEvidenceSink,
    canonical_json,
    write_evidence_archive,
)
from integrations.isaac_sim.motion_policy_executor import ACTION_VERSION, MotionPolicyContractError
from integrations.isaac_sim.recorded_motion_policy import (
    RECORDED_MOTION_SCHEMA,
    RecordedMotionPolicy,
    recorded_motion_from_evidence_archive,
)

SNAPSHOT_ID = "66666666-6666-4666-8666-666666666666"
SNAPSHOT_HASH = "a" * 64


def _payload() -> dict:
    return {
        "schema": RECORDED_MOTION_SCHEMA,
        "world_snapshot": {"id": SNAPSHOT_ID, "sha256": SNAPSHOT_HASH},
        "source_evidence_manifest_sha256": "b" * 64,
        "joint_names": ["left", "right"],
        "joint_position_targets": [[0.2, -0.2], [0.3, -0.3]],
    }


def _observation(sequence: int = 0) -> dict:
    return {
        "sequence": sequence,
        "world_snapshot": {"id": SNAPSHOT_ID, "sha256": SNAPSHOT_HASH},
        "robot": {"joint_names": ["left", "right"]},
    }


def test_replays_named_targets_through_policy_inference_contract() -> None:
    policy = RecordedMotionPolicy(_payload())

    inference = policy.infer(_observation(), recurrent_state=None)

    action = json.loads(inference.action_json)
    assert action == {
        "contract_version": ACTION_VERSION,
        "sequence": 0,
        "kind": "joint_position_targets",
        "joint_names": ["left", "right"],
        "joint_position_targets": [0.2, -0.2],
        "recurrent_state_sha256": None,
    }
    assert inference.model_input == canonical_json(_observation())
    assert inference.model_output == inference.action_json
    assert policy.action_count == 2
    assert policy.action_mapping_payload()["source_evidence_manifest_sha256"] == "b" * 64


def test_load_requires_canonical_hash_bound_artifact(tmp_path) -> None:
    path = tmp_path / "recorded-motion.json"
    path.write_bytes(canonical_json(_payload()) + b"\n")

    policy = RecordedMotionPolicy.from_path(path)

    assert policy.world_snapshot_id == SNAPSHOT_ID
    assert len(policy.artifact_sha256) == 64


@pytest.mark.parametrize(
    ("mutation", "message"),
    [
        (lambda payload: payload["world_snapshot"].update(id="snapshot-1"), "UUID"),
        (lambda payload: payload.update(source_evidence_manifest_sha256="A" * 64), "SHA-256"),
        (lambda payload: payload.update(joint_names=["left", "left"]), "unique"),
        (lambda payload: payload.update(joint_position_targets=[[0.2]]), "dimensions"),
    ],
)
def test_rejects_malformed_recorded_motion(mutation, message: str) -> None:
    payload = _payload()
    mutation(payload)

    with pytest.raises(MotionPolicyContractError, match=message):
        RecordedMotionPolicy(payload)


@pytest.mark.parametrize(
    ("observation", "message"),
    [
        (
            {
                **_observation(),
                "world_snapshot": {"id": SNAPSHOT_ID, "sha256": "c" * 64},
            },
            "different world snapshot",
        ),
        ({**_observation(), "robot": {"joint_names": ["right", "left"]}}, "joint order"),
        (_observation(sequence=2), "exhausted"),
    ],
)
def test_refuses_replay_outside_attested_execution_context(observation, message: str) -> None:
    policy = RecordedMotionPolicy(_payload())

    with pytest.raises(MotionPolicyContractError, match=message):
        policy.infer(observation, recurrent_state=None)


def test_rejects_noncanonical_file_even_when_json_is_valid(tmp_path) -> None:
    path = tmp_path / "recorded-motion.json"
    path.write_text(json.dumps(_payload(), indent=2), encoding="utf-8")

    with pytest.raises(MotionPolicyContractError, match="canonical JSON"):
        RecordedMotionPolicy.from_path(path)


def _source_archive(
    tmp_path: Path,
    *,
    accepted: bool = True,
    corrupt_action_hash: bool = False,
) -> Path:
    root = tmp_path / "source"
    sink = FileEvidenceSink(root)
    for sequence, targets in enumerate(([0.2, -0.2], [0.3, -0.3])):
        action = {
            "contract_version": ACTION_VERSION,
            "sequence": sequence,
            "kind": "joint_position_targets",
            "joint_names": ["left", "right"],
            "joint_position_targets": targets,
            "recurrent_state_sha256": None,
        }
        action_json = canonical_json(action)
        observation = {"world_snapshot": {"id": SNAPSHOT_ID, "sha256": SNAPSHOT_HASH}}
        sink.record(
            {
                "sequence": sequence,
                "observation": observation,
                "observation_sha256": hashlib.sha256(canonical_json(observation)).hexdigest(),
                "action": action,
                "action_sha256": (
                    "f" * 64
                    if corrupt_action_hash
                    else hashlib.sha256(action_json).hexdigest()
                ),
                "model_input_sha256": hashlib.sha256(b"input").hexdigest(),
                "model_output_sha256": hashlib.sha256(b"output").hexdigest(),
                "safety": {"accepted": accepted},
            },
            action_json=action_json,
            model_input=b"input",
            model_output=b"output",
            recurrent_state=None,
        )
    destination = tmp_path / "source.tar"
    write_evidence_archive(root, destination)
    return destination


def test_derives_deterministic_motion_from_complete_accepted_evidence(tmp_path) -> None:
    payload = recorded_motion_from_evidence_archive(_source_archive(tmp_path))

    assert payload["world_snapshot"] == {"id": SNAPSHOT_ID, "sha256": SNAPSHOT_HASH}
    assert payload["joint_names"] == ["left", "right"]
    assert payload["joint_position_targets"] == [[0.2, -0.2], [0.3, -0.3]]
    assert len(payload["source_evidence_manifest_sha256"]) == 64


def test_refuses_to_replay_source_evidence_with_rejected_actions(tmp_path) -> None:
    with pytest.raises(MotionPolicyContractError, match="unaccepted action"):
        recorded_motion_from_evidence_archive(_source_archive(tmp_path, accepted=False))


def test_refuses_source_evidence_that_does_not_bind_its_action_bytes(tmp_path) -> None:
    with pytest.raises(MotionPolicyContractError, match="action integrity"):
        recorded_motion_from_evidence_archive(
            _source_archive(tmp_path, corrupt_action_hash=True)
        )
