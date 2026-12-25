"""Validate and retain immutable sensor-ray coverage evidence."""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from typing import Any, Literal

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.models.knowledge.spatial_coverage import SpatialCoverageEvidence

MAX_COVERAGE_RAY_METRES = 1_000.0
MAX_LOCAL_COORDINATE_METRES = 1_000_000.0


@dataclass(frozen=True)
class SpatialCoverageInput:
    source_claim_key: str
    frame_entity_id: uuid.UUID
    observer_entity_id: uuid.UUID
    origin_m: tuple[float, float, float]
    endpoint_m: tuple[float, float, float]
    terminal_kind: Literal["clear", "occupied"]
    observed_at: datetime
    confidence: float | None
    source_locator: dict[str, Any]


@dataclass(frozen=True)
class SpatialCoverageWrite:
    evidence: SpatialCoverageEvidence
    inserted: bool


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _hash(value: Any) -> str:
    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def persist_spatial_coverage_evidence(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
    site_model_id: uuid.UUID,
    source_operation_run_id: uuid.UUID,
    evidence: SpatialCoverageInput,
) -> SpatialCoverageWrite:
    """Persist one measured ray idempotently and reject changed replays."""

    if evidence.observed_at.tzinfo is None or evidence.observed_at.utcoffset() is None:
        raise ValueError("spatial coverage time must include a timezone")
    if not evidence.source_claim_key:
        raise ValueError("spatial coverage requires a stable source claim key")
    coordinates = (*evidence.origin_m, *evidence.endpoint_m)
    if not all(
        math.isfinite(value) and abs(value) <= MAX_LOCAL_COORDINATE_METRES
        for value in coordinates
    ):
        raise ValueError("spatial coverage coordinates must be finite local metre values")
    ray_length = math.dist(evidence.origin_m, evidence.endpoint_m)
    if not 0 < ray_length <= MAX_COVERAGE_RAY_METRES:
        raise ValueError(
            f"spatial coverage ray length must be above zero and at most "
            f"{MAX_COVERAGE_RAY_METRES:g} metres"
        )
    if evidence.terminal_kind not in {"clear", "occupied"}:
        raise ValueError("spatial coverage terminal kind must be clear or occupied")
    if evidence.confidence is not None and (
        not math.isfinite(evidence.confidence) or not 0 <= evidence.confidence <= 1
    ):
        raise ValueError("spatial coverage confidence must be between zero and one")
    observed_at = evidence.observed_at.astimezone(timezone.utc)
    source_identity = {
        "source_operation_run_id": str(source_operation_run_id),
        "source_claim_key": evidence.source_claim_key,
    }
    payload = {
        **asdict(evidence),
        "frame_entity_id": str(evidence.frame_entity_id),
        "observer_entity_id": str(evidence.observer_entity_id),
        "observed_at": observed_at.isoformat(),
    }
    claim_fingerprint = _hash(source_identity)
    payload_hash = _hash(payload)
    query = (
        select(SpatialCoverageEvidence)
        .where(col(SpatialCoverageEvidence.site_model_id) == site_model_id)
        .where(col(SpatialCoverageEvidence.claim_fingerprint) == claim_fingerprint)
        .where(col(SpatialCoverageEvidence.project_branch_id) == project_branch_id)
    )
    existing = session.exec(query).first()
    if existing is not None:
        if existing.payload_hash != payload_hash:
            raise ValueError("a spatial coverage source claim cannot be rewritten")
        return SpatialCoverageWrite(evidence=existing, inserted=False)
    row = SpatialCoverageEvidence(
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=project_branch_id,
        site_model_id=site_model_id,
        source_operation_run_id=source_operation_run_id,
        frame_entity_id=evidence.frame_entity_id,
        observer_entity_id=evidence.observer_entity_id,
        origin_x_m=evidence.origin_m[0],
        origin_y_m=evidence.origin_m[1],
        origin_z_m=evidence.origin_m[2],
        endpoint_x_m=evidence.endpoint_m[0],
        endpoint_y_m=evidence.endpoint_m[1],
        endpoint_z_m=evidence.endpoint_m[2],
        terminal_kind=evidence.terminal_kind,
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
            raise ValueError("a spatial coverage source claim cannot be rewritten")
        return SpatialCoverageWrite(evidence=winner, inserted=False)
    return SpatialCoverageWrite(evidence=row, inserted=True)


__all__ = [
    "MAX_COVERAGE_RAY_METRES",
    "SpatialCoverageInput",
    "SpatialCoverageWrite",
    "persist_spatial_coverage_evidence",
]
