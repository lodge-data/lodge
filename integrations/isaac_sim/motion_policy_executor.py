"""Simulator-neutral, evidence-complete execution of joint-motion policies."""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

OBSERVATION_VERSION = "lodge.motion-policy-observation.v1"
ACTION_VERSION = "lodge.motion-policy-action.v1"
MAX_ACTION_BYTES = 256 * 1024
MAX_MODEL_TENSOR_BYTES = 8 * 1024 * 1024
MAX_RECURRENT_STATE_BYTES = 8 * 1024 * 1024


class MotionPolicyContractError(ValueError):
    """Raised when policy I/O violates the versioned motion contract."""


class UnsafePolicyAction(RuntimeError):
    """Raised after a policy action is recorded and rejected by the safety gate."""


@dataclass(frozen=True)
class PolicyArtifact:
    name: str
    version: str
    checkpoint_sha256: str
    configuration_sha256: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.name, str)
            or not 1 <= len(self.name) <= 128
            or not isinstance(self.version, str)
            or not 1 <= len(self.version) <= 128
        ):
            raise MotionPolicyContractError("policy name and version are required")
        _require_sha256(self.checkpoint_sha256, label="policy checkpoint")
        _require_sha256(self.configuration_sha256, label="policy configuration")

    def as_payload(self) -> dict[str, str]:
        return {
            "name": self.name,
            "version": self.version,
            "checkpoint_sha256": self.checkpoint_sha256,
            "configuration_sha256": self.configuration_sha256,
        }


@dataclass(frozen=True)
class PolicyInference:
    action_json: bytes
    model_input: bytes | None = None
    model_output: bytes | None = None
    recurrent_state: bytes | None = None

    def __post_init__(self) -> None:
        if not isinstance(self.action_json, bytes) or not self.action_json:
            raise MotionPolicyContractError("policy action output must be non-empty JSON bytes")
        if len(self.action_json) > MAX_ACTION_BYTES:
            raise MotionPolicyContractError("policy action output exceeds the byte limit")
        _optional_bytes(
            self.model_input,
            maximum_bytes=MAX_MODEL_TENSOR_BYTES,
            label="policy model input",
        )
        _optional_bytes(
            self.model_output,
            maximum_bytes=MAX_MODEL_TENSOR_BYTES,
            label="policy model output",
        )
        if self.recurrent_state is not None and not isinstance(self.recurrent_state, bytes):
            raise MotionPolicyContractError("policy recurrent state must be bytes")
        state_too_large = (
            self.recurrent_state is not None
            and len(self.recurrent_state) > MAX_RECURRENT_STATE_BYTES
        )
        if state_too_large:
            raise MotionPolicyContractError("policy recurrent state exceeds the byte limit")


@dataclass(frozen=True)
class SafetyDecision:
    accepted: bool
    reason: str
    checks: tuple[str, ...]

    def __post_init__(self) -> None:
        if not isinstance(self.accepted, bool):
            raise MotionPolicyContractError("safety acceptance must be boolean")
        if not isinstance(self.reason, str) or not 1 <= len(self.reason) <= 1_024:
            raise MotionPolicyContractError("safety decision requires a reason")
        if not 1 <= len(self.checks) <= 64 or any(
            not isinstance(check, str) or not 1 <= len(check) <= 128 for check in self.checks
        ):
            raise MotionPolicyContractError("safety decision requires named checks")

    def as_payload(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "reason": self.reason,
            "checks": list(self.checks),
        }


@dataclass(frozen=True)
class MotionPolicyAction:
    sequence: int
    joint_names: tuple[str, ...]
    joint_position_targets: tuple[float, ...]
    recurrent_state_sha256: str | None

    @classmethod
    def from_payload(cls, payload: Mapping[str, Any]) -> MotionPolicyAction:
        expected_fields = {
            "contract_version",
            "sequence",
            "kind",
            "joint_names",
            "joint_position_targets",
            "recurrent_state_sha256",
        }
        if set(payload) != expected_fields:
            raise MotionPolicyContractError(
                "motion-policy action fields do not match the declared contract"
            )
        if payload.get("contract_version") != ACTION_VERSION:
            raise MotionPolicyContractError("unsupported motion-policy action contract")
        if payload.get("kind") != "joint_position_targets":
            raise MotionPolicyContractError("unsupported motion-policy action kind")
        sequence = payload.get("sequence")
        if isinstance(sequence, bool) or not isinstance(sequence, int) or sequence < 0:
            raise MotionPolicyContractError("action sequence must be a non-negative integer")
        joint_names = _joint_names(payload.get("joint_names"))
        targets = _finite_values(
            payload.get("joint_position_targets"),
            length=len(joint_names),
            label="joint position targets",
        )
        state_hash = payload.get("recurrent_state_sha256")
        if state_hash is not None:
            _require_sha256(state_hash, label="recurrent state")
        return cls(sequence, joint_names, targets, state_hash)

    def as_payload(self) -> dict[str, Any]:
        return {
            "contract_version": ACTION_VERSION,
            "sequence": self.sequence,
            "kind": "joint_position_targets",
            "joint_names": list(self.joint_names),
            "joint_position_targets": list(self.joint_position_targets),
            "recurrent_state_sha256": self.recurrent_state_sha256,
        }


class MotionPolicyExecutor:
    """Mediate one motion policy through measured state, safety, and evidence."""

    def __init__(
        self,
        *,
        operation_run_id: str,
        world_snapshot_id: str,
        world_snapshot_sha256: str,
        policy_artifact: PolicyArtifact,
        robot: Any,
        policy: Any,
        safety_gate: Any,
        evidence_sink: Any,
    ) -> None:
        _require_uuid(operation_run_id, label="operation run")
        _require_uuid(world_snapshot_id, label="world snapshot")
        _require_sha256(world_snapshot_sha256, label="world snapshot")
        self._operation_run_id = operation_run_id
        self._world_snapshot_id = world_snapshot_id
        self._world_snapshot_sha256 = world_snapshot_sha256
        self._policy_artifact = policy_artifact
        self._robot = robot
        self._policy = policy
        self._safety_gate = safety_gate
        self._evidence_sink = evidence_sink
        self._sequence = 0
        self._recurrent_state: bytes | None = None

    def step(
        self,
        *,
        phase: str,
        goal_position_m: Sequence[float],
        goal_orientation_wxyz: Sequence[float],
        monotonic_time_s: float,
    ) -> dict[str, Any]:
        if not phase:
            raise MotionPolicyContractError("motion phase is required")
        joint_names, positions, velocities = self._robot.read_joint_state()
        names = _joint_names(joint_names)
        position_values = _finite_values(positions, length=len(names), label="joint positions")
        velocity_values = _finite_values(velocities, length=len(names), label="joint velocities")
        observation = {
            "contract_version": OBSERVATION_VERSION,
            "sequence": self._sequence,
            "monotonic_time_s": _finite_number(monotonic_time_s, label="monotonic time"),
            "operation_run_id": self._operation_run_id,
            "world_snapshot": {
                "id": self._world_snapshot_id,
                "sha256": self._world_snapshot_sha256,
            },
            "phase": phase,
            "goal": {
                "position_m": list(
                    _finite_values(goal_position_m, length=3, label="goal position")
                ),
                "orientation_wxyz": list(_normalized_quaternion(goal_orientation_wxyz)),
            },
            "robot": {
                "joint_names": list(names),
                "joint_positions": list(position_values),
                "joint_velocities": list(velocity_values),
            },
            "recurrent_state_sha256": _sha256(self._recurrent_state)
            if self._recurrent_state is not None
            else None,
        }
        observation_sha256 = _payload_sha256(observation)
        inference = self._policy.infer(observation, recurrent_state=self._recurrent_state)
        if not isinstance(inference, PolicyInference):
            raise MotionPolicyContractError("policy inference returned an invalid result")
        action_sha256 = _sha256(inference.action_json)
        evidence: dict[str, Any] = {
            "sequence": self._sequence,
            "policy": self._policy_artifact.as_payload(),
            "observation": observation,
            "observation_sha256": observation_sha256,
            "action_sha256": action_sha256,
            "model_input_sha256": _sha256(inference.model_input)
            if inference.model_input is not None
            else None,
            "model_output_sha256": _sha256(inference.model_output)
            if inference.model_output is not None
            else None,
        }
        try:
            action_payload = _decode_action(inference.action_json)
            action = MotionPolicyAction.from_payload(action_payload)
            if action.sequence != self._sequence:
                raise MotionPolicyContractError(
                    "policy action sequence does not match its observation"
                )
            if action.joint_names != names:
                raise MotionPolicyContractError(
                    "policy action joint order does not match measured state"
                )
            next_state_hash = (
                _sha256(inference.recurrent_state)
                if inference.recurrent_state is not None
                else None
            )
            if action.recurrent_state_sha256 != next_state_hash:
                raise MotionPolicyContractError(
                    "policy recurrent-state hash does not match returned bytes"
                )
            decision = self._safety_gate.evaluate(observation, action_payload)
            if not isinstance(decision, SafetyDecision):
                raise MotionPolicyContractError("safety gate returned an invalid decision")
        except MotionPolicyContractError as exc:
            evidence["contract_error"] = str(exc)
            self._record_evidence(evidence, inference)
            raise
        evidence["action"] = action_payload
        evidence["safety"] = decision.as_payload()
        self._record_evidence(evidence, inference)
        if not decision.accepted:
            raise UnsafePolicyAction(decision.reason)
        self._robot.apply_joint_position_targets(
            joint_names=action.joint_names,
            positions=action.joint_position_targets,
        )
        self._recurrent_state = inference.recurrent_state
        self._sequence += 1
        return evidence

    def _record_evidence(
        self,
        evidence: dict[str, Any],
        inference: PolicyInference,
    ) -> None:
        self._evidence_sink.record(
            evidence,
            action_json=inference.action_json,
            model_input=inference.model_input,
            model_output=inference.model_output,
            recurrent_state=inference.recurrent_state,
        )


def _optional_bytes(value: Any, *, maximum_bytes: int, label: str) -> None:
    if value is None:
        return
    if not isinstance(value, bytes):
        raise MotionPolicyContractError(f"{label} must be bytes")
    if len(value) > maximum_bytes:
        raise MotionPolicyContractError(f"{label} exceeds the byte limit")


def _joint_names(values: Any) -> tuple[str, ...]:
    if not isinstance(values, (list, tuple)) or not values:
        raise MotionPolicyContractError("joint names must be a non-empty sequence")
    names = tuple(values)
    invalid_name = any(not isinstance(name, str) or not name for name in names)
    if invalid_name or len(set(names)) != len(names):
        raise MotionPolicyContractError("joint names must be unique non-empty strings")
    return names


def _finite_values(values: Any, *, length: int, label: str) -> tuple[float, ...]:
    if not isinstance(values, (list, tuple)) or len(values) != length:
        raise MotionPolicyContractError(f"{label} must contain {length} values")
    result = tuple(_finite_number(value, label=label) for value in values)
    return result


def _finite_number(value: Any, *, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise MotionPolicyContractError(f"{label} must be numeric")
    result = float(value)
    if not math.isfinite(result):
        raise MotionPolicyContractError(f"{label} must be finite")
    return result


def _normalized_quaternion(values: Any) -> tuple[float, float, float, float]:
    result = _finite_values(values, length=4, label="goal orientation")
    norm = math.sqrt(sum(value * value for value in result))
    if norm < 1e-9:
        raise MotionPolicyContractError("goal orientation cannot be zero")
    return tuple(value / norm for value in result)


def _require_sha256(value: Any, *, label: str) -> None:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(character not in "0123456789abcdef" for character in value)
    ):
        raise MotionPolicyContractError(f"{label} SHA-256 is invalid")


def _require_uuid(value: Any, *, label: str) -> None:
    try:
        parsed = uuid.UUID(value) if isinstance(value, str) else None
    except ValueError as exc:
        raise MotionPolicyContractError(f"{label} identity must be a canonical UUID") from exc
    if parsed is None or str(parsed) != value:
        raise MotionPolicyContractError(f"{label} identity must be a canonical UUID")


def _sha256(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _payload_sha256(payload: Mapping[str, Any]) -> str:
    encoded = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")
    return _sha256(encoded)


def _decode_action(value: bytes) -> dict[str, Any]:
    try:
        payload = json.loads(value)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MotionPolicyContractError("policy action output is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise MotionPolicyContractError("policy action output must be a JSON object")
    return payload


__all__ = [
    "ACTION_VERSION",
    "MAX_MODEL_TENSOR_BYTES",
    "OBSERVATION_VERSION",
    "MotionPolicyExecutor",
    "MotionPolicyContractError",
    "PolicyArtifact",
    "PolicyInference",
    "SafetyDecision",
    "UnsafePolicyAction",
]
