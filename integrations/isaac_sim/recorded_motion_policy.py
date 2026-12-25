"""Deterministic joint-motion playback through the governed policy boundary."""

from __future__ import annotations

import hashlib
import json
import math
import tarfile
import uuid
from pathlib import Path
from typing import Any, Mapping

try:
    from .motion_policy_evidence import canonical_json, validate_evidence_archive
    from .motion_policy_executor import (
        ACTION_VERSION,
        MotionPolicyAction,
        MotionPolicyContractError,
        PolicyInference,
    )
except ImportError:
    from motion_policy_evidence import canonical_json, validate_evidence_archive
    from motion_policy_executor import (
        ACTION_VERSION,
        MotionPolicyAction,
        MotionPolicyContractError,
        PolicyInference,
    )

RECORDED_MOTION_SCHEMA = "lodge.recorded-joint-motion.v1"
RECORDED_MOTION_INPUT = "recorded-motion.json"
RECORDED_MOTION_CONTENT_TYPES = frozenset(
    {"application/json", "application/vnd.lodge.recorded-joint-motion+json"}
)
MAX_RECORDED_ACTIONS = 5_000
MAX_RECORDED_MOTION_BYTES = 16 * 1024 * 1024


class RecordedMotionPolicy:
    """Replay an attested action sequence without bypassing safety or evidence."""

    def __init__(self, payload: Mapping[str, Any]) -> None:
        parsed = _parse_payload(payload)
        self.world_snapshot_id = parsed["world_snapshot"]["id"]
        self.world_snapshot_sha256 = parsed["world_snapshot"]["sha256"]
        self.source_evidence_manifest_sha256 = parsed["source_evidence_manifest_sha256"]
        self.joint_names = tuple(parsed["joint_names"])
        self._actions = tuple(tuple(action) for action in parsed["joint_position_targets"])
        self.artifact_sha256 = hashlib.sha256(canonical_json(parsed) + b"\n").hexdigest()

    @classmethod
    def from_path(cls, path: Path) -> RecordedMotionPolicy:
        if path.is_symlink() or not path.is_file():
            raise MotionPolicyContractError("recorded motion artifact is unavailable or unsafe")
        if path.stat().st_size > MAX_RECORDED_MOTION_BYTES:
            raise MotionPolicyContractError("recorded motion artifact exceeds the byte limit")
        raw = path.read_bytes()
        try:
            payload = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise MotionPolicyContractError("recorded motion artifact is not valid JSON") from exc
        if not isinstance(payload, dict) or raw != canonical_json(payload) + b"\n":
            raise MotionPolicyContractError("recorded motion artifact must use canonical JSON")
        return cls(payload)

    @property
    def action_count(self) -> int:
        return len(self._actions)

    def infer(
        self,
        observation: dict[str, Any],
        *,
        recurrent_state: bytes | None,
    ) -> PolicyInference:
        if recurrent_state is not None:
            raise MotionPolicyContractError("recorded motion does not accept recurrent state")
        snapshot = observation.get("world_snapshot")
        if snapshot != {
            "id": self.world_snapshot_id,
            "sha256": self.world_snapshot_sha256,
        }:
            raise MotionPolicyContractError(
                "recorded motion is bound to a different world snapshot"
            )
        sequence = observation.get("sequence")
        if isinstance(sequence, bool) or not isinstance(sequence, int):
            raise MotionPolicyContractError("recorded motion observation sequence is invalid")
        if sequence < 0 or sequence >= len(self._actions):
            raise MotionPolicyContractError("recorded motion action sequence is exhausted")
        measured_names = observation.get("robot", {}).get("joint_names")
        if measured_names != list(self.joint_names):
            raise MotionPolicyContractError(
                "recorded motion joint order does not match measured state"
            )
        action = {
            "contract_version": ACTION_VERSION,
            "sequence": sequence,
            "kind": "joint_position_targets",
            "joint_names": list(self.joint_names),
            "joint_position_targets": list(self._actions[sequence]),
            "recurrent_state_sha256": None,
        }
        return PolicyInference(
            action_json=canonical_json(action),
            model_input=canonical_json(observation),
            model_output=canonical_json(action),
        )

    def action_mapping_payload(self) -> dict[str, Any]:
        return {
            "formula": "recorded named joint position targets",
            "action_count": len(self._actions),
            "source_evidence_manifest_sha256": self.source_evidence_manifest_sha256,
        }


def recorded_motion_from_evidence_archive(path: Path) -> dict[str, Any]:
    """Derive deterministic playback from a complete, accepted motion evidence archive."""

    validation = validate_evidence_archive(path, require_model_io=True)
    snapshot: dict[str, str] | None = None
    joint_names: list[str] | None = None
    targets: list[list[float]] = []
    with tarfile.open(path, mode="r:") as archive:
        for sequence in range(validation["inference_count"]):
            directory = f"steps/{sequence:06d}"
            record, _record_bytes = _read_archive_json(
                archive, f"{directory}/evidence.json"
            )
            action_payload, action_bytes = _read_archive_json(
                archive, f"{directory}/action.json"
            )
            action = MotionPolicyAction.from_payload(action_payload)
            if action.sequence != sequence:
                raise MotionPolicyContractError("recorded source action sequence is not contiguous")
            if record.get("action") != action_payload or record.get("sequence") != sequence:
                raise MotionPolicyContractError(
                    "recorded source action does not match its evidence"
                )
            if action_bytes != canonical_json(action_payload) or record.get(
                "action_sha256"
            ) != hashlib.sha256(action_bytes).hexdigest():
                raise MotionPolicyContractError("recorded source action integrity failed")
            safety = record.get("safety")
            if not isinstance(safety, dict) or safety.get("accepted") is not True:
                raise MotionPolicyContractError("recorded source contains an unaccepted action")
            observation = record.get("observation")
            current_snapshot = (
                observation.get("world_snapshot") if isinstance(observation, dict) else None
            )
            if not isinstance(current_snapshot, dict):
                raise MotionPolicyContractError("recorded source has no world snapshot provenance")
            if record.get("observation_sha256") != hashlib.sha256(
                canonical_json(observation)
            ).hexdigest():
                raise MotionPolicyContractError("recorded source observation integrity failed")
            artifacts = record.get("artifacts")
            if not isinstance(artifacts, dict) or any(
                record.get(field) != artifacts.get(name, {}).get("sha256")
                for field, name in (
                    ("model_input_sha256", "model_input.bin"),
                    ("model_output_sha256", "model_output.bin"),
                )
            ):
                raise MotionPolicyContractError("recorded source model evidence integrity failed")
            if snapshot is None:
                snapshot = dict(current_snapshot)
                joint_names = list(action.joint_names)
            if current_snapshot != snapshot:
                raise MotionPolicyContractError("recorded source spans multiple world snapshots")
            if list(action.joint_names) != joint_names:
                raise MotionPolicyContractError(
                    "recorded source joint identity changes between steps"
                )
            targets.append(list(action.joint_position_targets))
    if snapshot is None or joint_names is None or not targets:
        raise MotionPolicyContractError("recorded source contains no accepted motion")
    return _parse_payload(
        {
            "schema": RECORDED_MOTION_SCHEMA,
            "world_snapshot": snapshot,
            "source_evidence_manifest_sha256": validation["manifest_sha256"],
            "joint_names": joint_names,
            "joint_position_targets": targets,
        }
    )


def _read_archive_json(archive: tarfile.TarFile, name: str) -> tuple[dict[str, Any], bytes]:
    try:
        member = archive.getmember(name)
    except KeyError as exc:
        raise MotionPolicyContractError(f"recorded source is missing {name}") from exc
    source = archive.extractfile(member)
    if source is None:
        raise MotionPolicyContractError(f"recorded source could not read {name}")
    raw = source.read()
    try:
        payload = json.loads(raw)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise MotionPolicyContractError(f"recorded source {name} is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise MotionPolicyContractError(f"recorded source {name} must contain a JSON object")
    return payload, raw


def _parse_payload(value: Mapping[str, Any]) -> dict[str, Any]:
    expected = {
        "schema",
        "world_snapshot",
        "source_evidence_manifest_sha256",
        "joint_names",
        "joint_position_targets",
    }
    if set(value) != expected or value.get("schema") != RECORDED_MOTION_SCHEMA:
        raise MotionPolicyContractError("recorded motion fields do not match the declared schema")
    snapshot = value.get("world_snapshot")
    if not isinstance(snapshot, dict) or set(snapshot) != {"id", "sha256"}:
        raise MotionPolicyContractError("recorded motion requires exact world snapshot provenance")
    _require_uuid(snapshot.get("id"), label="recorded motion world snapshot")
    _require_sha256(snapshot.get("sha256"), label="recorded motion world snapshot")
    source_hash = value.get("source_evidence_manifest_sha256")
    _require_sha256(source_hash, label="recorded motion source evidence manifest")
    names = value.get("joint_names")
    if (
        not isinstance(names, list)
        or not names
        or len(names) > 128
        or any(not isinstance(name, str) or not name or len(name) > 128 for name in names)
        or len(set(names)) != len(names)
    ):
        raise MotionPolicyContractError("recorded motion requires unique joint names")
    actions = value.get("joint_position_targets")
    if not isinstance(actions, list) or not 1 <= len(actions) <= MAX_RECORDED_ACTIONS:
        raise MotionPolicyContractError("recorded motion action count is outside its limit")
    parsed_actions: list[list[float]] = []
    for action in actions:
        if not isinstance(action, list) or len(action) != len(names):
            raise MotionPolicyContractError("recorded motion action dimensions do not match joints")
        if any(
            isinstance(component, bool)
            or not isinstance(component, (int, float))
            or not math.isfinite(float(component))
            for component in action
        ):
            raise MotionPolicyContractError("recorded motion targets must be finite numbers")
        parsed_actions.append([float(component) for component in action])
    return {
        "schema": RECORDED_MOTION_SCHEMA,
        "world_snapshot": {"id": snapshot["id"], "sha256": snapshot["sha256"]},
        "source_evidence_manifest_sha256": source_hash,
        "joint_names": list(names),
        "joint_position_targets": parsed_actions,
    }


def _require_sha256(value: object, *, label: str) -> None:
    if (
        not isinstance(value, str)
        or len(value) != 64
        or any(character not in "0123456789abcdef" for character in value)
    ):
        raise MotionPolicyContractError(f"{label} SHA-256 is invalid")


def _require_uuid(value: object, *, label: str) -> None:
    try:
        parsed = uuid.UUID(value) if isinstance(value, str) else None
    except ValueError as exc:
        raise MotionPolicyContractError(f"{label} identity must be a canonical UUID") from exc
    if parsed is None or str(parsed) != value:
        raise MotionPolicyContractError(f"{label} identity must be a canonical UUID")


__all__ = [
    "MAX_RECORDED_ACTIONS",
    "RECORDED_MOTION_CONTENT_TYPES",
    "RECORDED_MOTION_INPUT",
    "RECORDED_MOTION_SCHEMA",
    "RecordedMotionPolicy",
    "recorded_motion_from_evidence_archive",
]
