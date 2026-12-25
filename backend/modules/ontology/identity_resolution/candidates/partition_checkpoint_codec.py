"""Compact encoding for candidate-partition restart artifacts."""

from __future__ import annotations

import base64
import hashlib
import json
import uuid
from typing import Any

from backend.models.knowledge.identity_resolution import (
    RESOLUTION_CANDIDATE_ACTIONS,
    EntityResolutionCandidate,
    EntityResolutionContract,
    EntityResolutionRun,
)

PAIR_BYTES = 33
_ACTION_TO_CODE = {
    "": 0,
    **{action: index for index, action in enumerate(RESOLUTION_CANDIDATE_ACTIONS, start=1)},
}
_CODE_TO_ACTION = {code: action for action, code in _ACTION_TO_CODE.items()}


class ResolutionPartitionCheckpointError(RuntimeError):
    """A partition checkpoint cannot be restored without changing semantics."""


def serialize_candidate(
    candidate: EntityResolutionCandidate,
    *,
    persisted: bool,
) -> dict[str, Any]:
    return {
        "pair_key": candidate.pair_key,
        "source_entity_id": str(candidate.source_entity_id),
        "candidate_entity_id": str(candidate.candidate_entity_id),
        "source_kind": candidate.source_kind,
        "score": candidate.score,
        "action": candidate.action,
        "explanation": candidate.explanation,
        "evidence": candidate.evidence or {},
        "persisted": persisted,
    }


def deserialize_candidate(
    payload: dict[str, Any],
    *,
    run: EntityResolutionRun,
    contract: EntityResolutionContract,
) -> EntityResolutionCandidate:
    return EntityResolutionCandidate(
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        run_id=run.id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        pair_key=str(payload["pair_key"]),
        source_entity_id=uuid.UUID(str(payload["source_entity_id"])),
        candidate_entity_id=uuid.UUID(str(payload["candidate_entity_id"])),
        source_kind=str(payload["source_kind"]),
        score=float(payload["score"]),
        action=str(payload["action"]),
        explanation=str(payload.get("explanation") or ""),
        evidence=dict(payload.get("evidence") or {}),
    )


def encode_pair_state(pair_keys: list[str], pair_actions: dict[str, str]) -> str:
    packed = bytearray(len(pair_keys) * PAIR_BYTES)
    offset = 0
    for pair_key in pair_keys:
        left, right = pair_key.split(":", 1)
        packed[offset : offset + 16] = uuid.UUID(left).bytes
        packed[offset + 16 : offset + 32] = uuid.UUID(right).bytes
        packed[offset + 32] = _ACTION_TO_CODE.get(pair_actions.get(pair_key, ""), 0)
        offset += PAIR_BYTES
    return base64.b64encode(packed).decode("ascii")


def decode_pair_state(encoded: str) -> list[tuple[str, str]]:
    try:
        packed = base64.b64decode(encoded, validate=True)
    except ValueError as exc:
        raise ResolutionPartitionCheckpointError("candidate pair state is invalid") from exc
    if len(packed) % PAIR_BYTES:
        raise ResolutionPartitionCheckpointError("candidate pair state length is invalid")
    pairs: list[tuple[str, str]] = []
    for offset in range(0, len(packed), PAIR_BYTES):
        left = uuid.UUID(bytes=packed[offset : offset + 16])
        right = uuid.UUID(bytes=packed[offset + 16 : offset + 32])
        code = packed[offset + 32]
        if code not in _CODE_TO_ACTION:
            raise ResolutionPartitionCheckpointError("candidate pair action code is invalid")
        pairs.append((f"{left}:{right}", _CODE_TO_ACTION[code]))
    return pairs


def pair_digest(pair_key: str) -> bytes:
    return hashlib.blake2b(pair_key.encode("utf-8"), digest_size=16).digest()


def json_value(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): json_value(item) for key, item in sorted(value.items(), key=str)}
    if isinstance(value, (set, frozenset, tuple, list)):
        values = [json_value(item) for item in value]
        return sorted(values, key=lambda item: json.dumps(item, sort_keys=True))
    if isinstance(value, uuid.UUID):
        return str(value)
    return value


__all__ = [
    "PAIR_BYTES",
    "ResolutionPartitionCheckpointError",
    "decode_pair_state",
    "deserialize_candidate",
    "encode_pair_state",
    "json_value",
    "pair_digest",
    "serialize_candidate",
]
