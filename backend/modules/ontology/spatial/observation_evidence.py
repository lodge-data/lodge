"""Append-only storage for spatial evidence that may not have a resolved identity."""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.models.knowledge.site_models import SpatialObservationEvidence

MAX_LOCAL_COORDINATE_METRES = 1_000_000.0


@dataclass(frozen=True)
class SpatialIdentityCandidate:
    entity_id: uuid.UUID
    likelihood: float


@dataclass(frozen=True)
class SpatialEvidenceInput:
    source_claim_key: str
    frame_entity_id: uuid.UUID
    observer_entity_id: uuid.UUID | None
    resolved_entity_id: uuid.UUID | None
    detection_id: str | None
    identity_candidates: tuple[SpatialIdentityCandidate, ...]
    position_m: tuple[float, float, float]
    orientation_quaternion_xyzw: tuple[float, float, float, float]
    observed_at: datetime
    confidence: float | None
    source_locator: dict[str, Any]


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _hash(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _candidate_payload(rows: tuple[SpatialIdentityCandidate, ...]) -> list[dict[str, Any]]:
    return sorted(
        (
            {"entity_id": str(candidate.entity_id), "likelihood": candidate.likelihood}
            for candidate in rows
        ),
        key=lambda candidate: candidate["entity_id"],
    )


def persist_spatial_evidence(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
    site_model_id: uuid.UUID,
    source_operation_run_id: uuid.UUID,
    evidence: SpatialEvidenceInput,
) -> SpatialObservationEvidence:
    """Persist one immutable source claim, rejecting changed replays."""

    if evidence.observed_at.tzinfo is None or evidence.observed_at.utcoffset() is None:
        raise ValueError("spatial evidence time must include a timezone")
    if not evidence.source_claim_key:
        raise ValueError("spatial evidence requires a stable source claim key")
    if evidence.resolved_entity_id is not None:
        if evidence.detection_id is not None or evidence.identity_candidates:
            raise ValueError("resolved spatial evidence cannot carry identity candidates")
    elif not evidence.detection_id or not 2 <= len(evidence.identity_candidates) <= 32:
        raise ValueError("ambiguous spatial evidence requires a detection and 2-32 candidates")
    candidate_ids = [candidate.entity_id for candidate in evidence.identity_candidates]
    if len(candidate_ids) != len(set(candidate_ids)):
        raise ValueError("spatial evidence cannot repeat identity candidates")
    if any(
        not math.isfinite(candidate.likelihood) or not 0 <= candidate.likelihood <= 1
        for candidate in evidence.identity_candidates
    ):
        raise ValueError("spatial evidence likelihoods must be between zero and one")
    if not all(
        math.isfinite(value) and abs(value) <= MAX_LOCAL_COORDINATE_METRES
        for value in evidence.position_m
    ):
        raise ValueError("spatial evidence coordinates must be finite local metre values")
    quaternion = evidence.orientation_quaternion_xyzw
    if not all(math.isfinite(value) and -1 <= value <= 1 for value in quaternion):
        raise ValueError("spatial evidence quaternion components must be finite and bounded")
    norm = sum(value * value for value in quaternion)
    if not 0.999999 <= norm <= 1.000001:
        raise ValueError("spatial evidence requires a unit quaternion")
    if evidence.confidence is not None and (
        not math.isfinite(evidence.confidence) or not 0 <= evidence.confidence <= 1
    ):
        raise ValueError("spatial evidence confidence must be between zero and one")
    observed_at = evidence.observed_at.astimezone(timezone.utc)
    candidates = _candidate_payload(evidence.identity_candidates)
    resolution_status = "resolved" if evidence.resolved_entity_id is not None else "ambiguous"
    source_identity = {
        "source_operation_run_id": str(source_operation_run_id),
        "source_claim_key": evidence.source_claim_key,
    }
    payload = {
        **asdict(evidence),
        "frame_entity_id": str(evidence.frame_entity_id),
        "observer_entity_id": (
            str(evidence.observer_entity_id) if evidence.observer_entity_id is not None else None
        ),
        "resolved_entity_id": (
            str(evidence.resolved_entity_id) if evidence.resolved_entity_id is not None else None
        ),
        "identity_candidates": candidates,
        "observed_at": observed_at.isoformat(),
    }
    claim_fingerprint = _hash(source_identity)
    payload_hash = _hash(payload)
    query = (
        select(SpatialObservationEvidence)
        .where(col(SpatialObservationEvidence.site_model_id) == site_model_id)
        .where(col(SpatialObservationEvidence.claim_fingerprint) == claim_fingerprint)
        .where(col(SpatialObservationEvidence.project_branch_id) == project_branch_id)
    )
    existing = session.exec(query).first()
    if existing is not None:
        if existing.payload_hash != payload_hash:
            raise ValueError("a spatial evidence source claim cannot be rewritten")
        return existing
    row = SpatialObservationEvidence(
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=project_branch_id,
        site_model_id=site_model_id,
        source_operation_run_id=source_operation_run_id,
        frame_entity_id=evidence.frame_entity_id,
        observer_entity_id=evidence.observer_entity_id,
        resolved_entity_id=evidence.resolved_entity_id,
        detection_id=evidence.detection_id,
        resolution_status=resolution_status,
        identity_candidates=candidates,
        x_m=evidence.position_m[0],
        y_m=evidence.position_m[1],
        z_m=evidence.position_m[2],
        qx=evidence.orientation_quaternion_xyzw[0],
        qy=evidence.orientation_quaternion_xyzw[1],
        qz=evidence.orientation_quaternion_xyzw[2],
        qw=evidence.orientation_quaternion_xyzw[3],
        observed_at=observed_at,
        confidence=evidence.confidence,
        source_locator=evidence.source_locator,
        claim_fingerprint=claim_fingerprint,
        payload_hash=payload_hash,
    )
    try:
        with session.begin_nested():
            session.add(row)
            session.flush()
    except IntegrityError:
        winner = session.exec(query).first()
        if winner is None:
            raise
        if winner.payload_hash != payload_hash:
            raise ValueError("a spatial evidence source claim cannot be rewritten")
        return winner
    return row


__all__ = [
    "SpatialEvidenceInput",
    "SpatialIdentityCandidate",
    "persist_spatial_evidence",
]
