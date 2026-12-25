from __future__ import annotations

import hashlib
import json

import pytest

from integrations.isaac_sim.motion_policy_executor import (
    ACTION_VERSION,
    MAX_ACTION_BYTES,
    MAX_MODEL_TENSOR_BYTES,
    OBSERVATION_VERSION,
    MotionPolicyContractError,
    MotionPolicyExecutor,
    PolicyArtifact,
    PolicyInference,
    SafetyDecision,
    UnsafePolicyAction,
)

HASH = "a" * 64
OPERATION_RUN_ID = "11111111-1111-4111-8111-111111111111"
WORLD_SNAPSHOT_ID = "66666666-6666-4666-8666-666666666666"


class _Robot:
    def __init__(self) -> None:
        self.applied: list[tuple[tuple[str, ...], tuple[float, ...]]] = []

    def read_joint_state(self):
        return ["left", "right"], [0.1, -0.1], [0.0, 0.0]

    def apply_joint_position_targets(self, *, joint_names, positions) -> None:
        self.applied.append((joint_names, positions))


class _Policy:
    def __init__(self) -> None:
        self.calls = []

    def infer(self, observation, *, recurrent_state):
        self.calls.append((observation, recurrent_state))
        state = f"state-{observation['sequence']}".encode()
        return PolicyInference(
            action_json=json.dumps(
                {
                    "contract_version": ACTION_VERSION,
                    "sequence": observation["sequence"],
                    "kind": "joint_position_targets",
                    "joint_names": ["left", "right"],
                    "joint_position_targets": [0.2, -0.2],
                    "recurrent_state_sha256": hashlib.sha256(state).hexdigest(),
                },
                separators=(",", ":"),
            ).encode(),
            model_input=f"observation-{observation['sequence']}".encode(),
            model_output=f"raw-action-{observation['sequence']}".encode(),
            recurrent_state=state,
        )


class _Safety:
    def __init__(self, *, accepted: bool = True) -> None:
        self.accepted = accepted
        self.calls = []

    def evaluate(self, observation, action):
        self.calls.append((observation, action))
        return SafetyDecision(
            accepted=self.accepted,
            reason="within joint, collision, and workspace bounds"
            if self.accepted
            else "collision forecast rejected target",
            checks=("joint_limits", "collision_forecast", "workspace_bounds"),
        )


class _Evidence:
    def __init__(self) -> None:
        self.records = []

    def record(
        self,
        evidence,
        *,
        action_json,
        model_input,
        model_output,
        recurrent_state,
    ) -> None:
        self.records.append((evidence, action_json, model_input, model_output, recurrent_state))


def _executor(*, accepted: bool = True):
    robot = _Robot()
    policy = _Policy()
    safety = _Safety(accepted=accepted)
    evidence = _Evidence()
    executor = MotionPolicyExecutor(
        operation_run_id=OPERATION_RUN_ID,
        world_snapshot_id=WORLD_SNAPSHOT_ID,
        world_snapshot_sha256=HASH,
        policy_artifact=PolicyArtifact("locomotion", "v7", HASH, "b" * 64),
        robot=robot,
        policy=policy,
        safety_gate=safety,
        evidence_sink=evidence,
    )
    return executor, robot, policy, safety, evidence


def test_applies_safe_actions_and_chains_exact_recurrent_state() -> None:
    executor, robot, policy, safety, evidence = _executor()

    first = executor.step(
        phase="walk_to_workcell",
        goal_position_m=[1.0, 2.0, 0.0],
        goal_orientation_wxyz=[2.0, 0.0, 0.0, 0.0],
        monotonic_time_s=0.0,
    )
    second = executor.step(
        phase="walk_to_workcell",
        goal_position_m=[1.0, 2.0, 0.0],
        goal_orientation_wxyz=[1.0, 0.0, 0.0, 0.0],
        monotonic_time_s=0.02,
    )

    assert robot.applied == [
        (("left", "right"), (0.2, -0.2)),
        (("left", "right"), (0.2, -0.2)),
    ]
    assert policy.calls[0][1] is None
    assert policy.calls[1][1] == b"state-0"
    assert first["observation"]["contract_version"] == OBSERVATION_VERSION
    assert first["observation"]["goal"]["orientation_wxyz"] == [1.0, 0.0, 0.0, 0.0]
    assert second["observation"]["recurrent_state_sha256"] == hashlib.sha256(b"state-0").hexdigest()
    assert len(first["observation_sha256"]) == 64
    assert len(first["action_sha256"]) == 64
    assert safety.calls[0] == (first["observation"], first["action"])
    assert [record[0] for record in evidence.records] == [first, second]
    assert json.loads(evidence.records[0][1]) == first["action"]
    assert evidence.records[0][2] == b"observation-0"
    assert evidence.records[0][3] == b"raw-action-0"
    assert evidence.records[0][4] == b"state-0"
    assert first["model_input_sha256"] == hashlib.sha256(b"observation-0").hexdigest()
    assert first["model_output_sha256"] == hashlib.sha256(b"raw-action-0").hexdigest()


def test_records_rejected_action_without_applying_or_advancing_state() -> None:
    executor, robot, policy, _safety, evidence = _executor(accepted=False)

    with pytest.raises(UnsafePolicyAction, match="collision forecast"):
        executor.step(
            phase="walk_to_workcell",
            goal_position_m=[1.0, 2.0, 0.0],
            goal_orientation_wxyz=[1.0, 0.0, 0.0, 0.0],
            monotonic_time_s=0.0,
        )

    assert robot.applied == []
    assert len(evidence.records) == 1
    assert evidence.records[0][0]["safety"]["accepted"] is False
    assert policy.calls[0][1] is None


def test_rejects_action_that_does_not_match_measured_joint_order() -> None:
    executor, robot, policy, _safety, evidence = _executor()
    original = policy.infer

    def mismatched(observation, *, recurrent_state):
        inference = original(observation, recurrent_state=recurrent_state)
        action = json.loads(inference.action_json)
        action["joint_names"] = ["right", "left"]
        return PolicyInference(
            action_json=json.dumps(action, separators=(",", ":")).encode(),
            recurrent_state=inference.recurrent_state,
        )

    policy.infer = mismatched

    with pytest.raises(MotionPolicyContractError, match="joint order"):
        executor.step(
            phase="walk_to_workcell",
            goal_position_m=[1.0, 2.0, 0.0],
            goal_orientation_wxyz=[1.0, 0.0, 0.0, 0.0],
            monotonic_time_s=0.0,
        )

    assert robot.applied == []
    assert len(evidence.records) == 1
    assert "joint order" in evidence.records[0][0]["contract_error"]
    assert json.loads(evidence.records[0][1])["joint_names"] == ["right", "left"]


def test_rejects_forged_recurrent_state_hash() -> None:
    executor, robot, policy, _safety, evidence = _executor()
    original = policy.infer

    def forged(observation, *, recurrent_state):
        inference = original(observation, recurrent_state=recurrent_state)
        action = json.loads(inference.action_json)
        action["recurrent_state_sha256"] = "c" * 64
        return PolicyInference(
            action_json=json.dumps(action, separators=(",", ":")).encode(),
            recurrent_state=inference.recurrent_state,
        )

    policy.infer = forged

    with pytest.raises(MotionPolicyContractError, match="does not match"):
        executor.step(
            phase="walk_to_workcell",
            goal_position_m=[1.0, 2.0, 0.0],
            goal_orientation_wxyz=[1.0, 0.0, 0.0, 0.0],
            monotonic_time_s=0.0,
        )

    assert robot.applied == []
    assert len(evidence.records) == 1
    assert "does not match" in evidence.records[0][0]["contract_error"]


def test_policy_cannot_declare_task_success_and_raw_output_is_preserved() -> None:
    executor, robot, policy, _safety, evidence = _executor()
    original = policy.infer

    def self_declared_success(observation, *, recurrent_state):
        inference = original(observation, recurrent_state=recurrent_state)
        action = json.loads(inference.action_json)
        action["task_succeeded"] = True
        return PolicyInference(
            action_json=json.dumps(action, separators=(",", ":")).encode(),
            recurrent_state=inference.recurrent_state,
        )

    policy.infer = self_declared_success

    with pytest.raises(MotionPolicyContractError, match="fields"):
        executor.step(
            phase="walk_to_workcell",
            goal_position_m=[1.0, 2.0, 0.0],
            goal_orientation_wxyz=[1.0, 0.0, 0.0, 0.0],
            monotonic_time_s=0.0,
        )

    assert robot.applied == []
    assert len(evidence.records) == 1
    assert json.loads(evidence.records[0][1])["task_succeeded"] is True


def test_bounds_policy_output_before_evidence_or_robot_application() -> None:
    with pytest.raises(MotionPolicyContractError, match="byte limit"):
        PolicyInference(action_json=b"x" * (MAX_ACTION_BYTES + 1))
    with pytest.raises(MotionPolicyContractError, match="model input.*byte limit"):
        PolicyInference(
            action_json=b"{}",
            model_input=b"x" * (MAX_MODEL_TENSOR_BYTES + 1),
        )


@pytest.mark.parametrize("value", ["A" * 64, "aa " * 21 + "a"])
def test_rejects_noncanonical_policy_artifact_hashes(value: str) -> None:
    with pytest.raises(MotionPolicyContractError, match="SHA-256"):
        PolicyArtifact("locomotion", "v7", value, HASH)


@pytest.mark.parametrize(
    ("operation_run_id", "world_snapshot_id"),
    [("operation-1", WORLD_SNAPSHOT_ID), (OPERATION_RUN_ID, "snapshot-1")],
)
def test_rejects_noncanonical_execution_identities(
    operation_run_id: str,
    world_snapshot_id: str,
) -> None:
    with pytest.raises(MotionPolicyContractError, match="canonical UUID"):
        MotionPolicyExecutor(
            operation_run_id=operation_run_id,
            world_snapshot_id=world_snapshot_id,
            world_snapshot_sha256=HASH,
            policy_artifact=PolicyArtifact("locomotion", "v7", HASH, "b" * 64),
            robot=_Robot(),
            policy=_Policy(),
            safety_gate=_Safety(),
            evidence_sink=_Evidence(),
        )


def test_rejects_non_string_policy_identity() -> None:
    with pytest.raises(MotionPolicyContractError, match="name and version"):
        PolicyArtifact(7, "v7", HASH, "b" * 64)  # type: ignore[arg-type]
