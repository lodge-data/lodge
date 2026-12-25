"""Derive auditable current spatial beliefs from append-only transform claims."""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from sqlmodel import Session

from backend.models.knowledge.site_models import (
    SiteModelEntityGeometry,
    SiteModelVersion,
    SpatialFrameTransform,
)
from backend.modules.ontology.projection.contract import REVIEW_STATUS_MANUAL_ASSERTED
from backend.modules.ontology.spatial.frame_graph import (
    normalize_quaternion,
    recent_frame_transform_claims,
)
from backend.modules.ontology.spatial.merged_identities import (
    SpatialIdentityFold,
    present_frame_claims,
    spatial_identity_fold,
)

DEFAULT_FUSION_WINDOW_MS = 250
DEFAULT_ABSOLUTE_TOLERANCE_M = 0.05
DEFAULT_RELATIVE_TOLERANCE = 1.0
DEFAULT_ORIENTATION_TOLERANCE_DEGREES = 30.0
MAX_FUSION_ITERATIONS = 32
BELIEF_NAMESPACE = uuid.UUID("6471cb04-90ba-4da9-bac9-564d3f67bf95")
BELIEF_SCHEMA = "lodge.spatial-belief.v1"


@dataclass(frozen=True)
class SpatialBeliefPolicy:
    fusion_window: timedelta
    absolute_tolerance_m: float
    relative_tolerance: float
    orientation_tolerance_degrees: float


@dataclass(frozen=True)
class SpatialBeliefResult:
    transforms: list[SpatialFrameTransform]
    audit_by_entity: dict[uuid.UUID, dict[str, Any]]
    candidate_transforms_by_id: dict[uuid.UUID, SpatialFrameTransform]
    # Transforms are keyed by presented ids, so poses resolve from the
    # presented root, and ``identity_fold`` covers every id they cite.
    root_entity_id: uuid.UUID
    identity_fold: SpatialIdentityFold


def box_geometry_dimensions(
    geometries: list[SiteModelEntityGeometry],
) -> dict[uuid.UUID, tuple[float, float, float]]:
    dimensions: dict[uuid.UUID, tuple[float, float, float]] = {}
    for row in geometries:
        if (
            row.geometry_kind == "box"
            and row.width_m is not None
            and row.depth_m is not None
            and row.height_m is not None
        ):
            dimensions[row.entity_id] = (row.width_m, row.depth_m, row.height_m)
        elif (
            row.geometry_kind == "glb"
            and row.bounds_width_m is not None
            and row.bounds_depth_m is not None
            and row.bounds_height_m is not None
        ):
            dimensions[row.entity_id] = (
                row.bounds_width_m,
                row.bounds_depth_m,
                row.bounds_height_m,
            )
    return dimensions


def current_frame_beliefs(
    session: Session,
    *,
    model: SiteModelVersion,
    as_of: datetime,
    geometry_dimensions: dict[uuid.UUID, tuple[float, float, float]] | None = None,
    identity_fold: SpatialIdentityFold | None = None,
) -> SpatialBeliefResult:
    """Resolve one current transform per entity without mutating source claims.

    Claims are presented on the entities that answer for them now, so claims
    stored under merged members fuse into their survivor's belief.
    ``geometry_dimensions`` must be keyed by presented ids.
    """

    policy = _policy(model)
    stored_claims = recent_frame_transform_claims(
        session,
        model=model,
        as_of=as_of,
        window=policy.fusion_window,
    )
    cited_ids = {model.facility_entity_id}
    for claim in stored_claims:
        cited_ids.update((claim.child_entity_id, claim.parent_entity_id))
    fold = (
        identity_fold.covering(session, cited_ids)
        if identity_fold is not None
        else spatial_identity_fold(session, project_id=model.project_id, entity_ids=cited_ids)
    )
    claims = present_frame_claims(stored_claims, fold, window=policy.fusion_window)
    grouped: dict[uuid.UUID, list[SpatialFrameTransform]] = {}
    for claim in claims:
        grouped.setdefault(claim.child_entity_id, []).append(claim)

    transforms: list[SpatialFrameTransform] = []
    audits: dict[uuid.UUID, dict[str, Any]] = {}
    for entity_id, entity_claims in grouped.items():
        selected, audit = _entity_belief(
            entity_claims,
            policy=policy,
            dimensions=(geometry_dimensions or {}).get(entity_id),
        )
        transforms.append(selected)
        if audit is not None:
            audits[entity_id] = audit
    return SpatialBeliefResult(
        transforms=transforms,
        audit_by_entity=audits,
        candidate_transforms_by_id={claim.id: claim for claim in claims},
        root_entity_id=fold.of(model.facility_entity_id),
        identity_fold=fold,
    )


def _entity_belief(
    claims: list[SpatialFrameTransform],
    *,
    policy: SpatialBeliefPolicy,
    dimensions: tuple[float, float, float] | None,
) -> tuple[SpatialFrameTransform, dict[str, Any] | None]:
    newest = claims[0]
    if newest.observed_at is None:
        return newest, None
    latest_time = newest.observed_at
    candidates = [
        claim
        for claim in claims
        if claim.observed_at is not None and latest_time - claim.observed_at <= policy.fusion_window
    ]
    manual = [
        claim
        for claim in candidates
        if claim.observed_at == latest_time and claim.review_status == REVIEW_STATUS_MANUAL_ASSERTED
    ]
    if manual:
        return manual[0], _selection_audit("manual_assertion", manual[0], candidates)

    candidates = _latest_per_source(candidates)
    if len(candidates) == 1:
        return candidates[0], None
    parent_groups: dict[uuid.UUID, list[SpatialFrameTransform]] = {}
    for claim in candidates:
        parent_groups.setdefault(claim.parent_entity_id, []).append(claim)
    ranked_groups = sorted(
        parent_groups.values(),
        key=lambda group: (
            -max(row.observed_at.timestamp() for row in group if row.observed_at is not None),
            -sum(_weight(row) for row in group),
            -len(group),
            str(group[0].parent_entity_id),
        ),
    )
    all_candidates = [row for group in ranked_groups for row in group]
    candidates = ranked_groups[0]
    parent_conflict = len(ranked_groups) > 1
    if len(candidates) == 1:
        return candidates[0], _selection_audit(
            "parent_frame_conflict", candidates[0], all_candidates
        )

    tolerance = max(
        policy.absolute_tolerance_m,
        math.dist((0.0, 0.0, 0.0), dimensions) * policy.relative_tolerance
        if dimensions is not None
        else 0.0,
    )
    initial = _weighted_geometric_median(candidates)
    orientation_center = _orientation_medoid(candidates)
    position_residuals = {row.id: math.dist(_position(row), initial) for row in candidates}
    orientation_residuals = {
        row.id: _quaternion_angle_degrees(_quaternion(row), orientation_center)
        for row in candidates
    }
    inliers = [
        row
        for row in candidates
        if position_residuals[row.id] <= tolerance
        and orientation_residuals[row.id] <= policy.orientation_tolerance_degrees
    ]
    two_source_conflict = len(candidates) == 2 and (
        math.dist(_position(candidates[0]), _position(candidates[1])) > tolerance
        or _quaternion_angle_degrees(_quaternion(candidates[0]), _quaternion(candidates[1]))
        > policy.orientation_tolerance_degrees
    )
    if two_source_conflict:
        winner = max(candidates, key=lambda row: (_weight(row), row.created_at, str(row.id)))
        return winner, _belief_audit(
            method="conflict_select_highest_confidence",
            selected=winner,
            candidates=all_candidates,
            inliers=[winner],
            position=_position(winner),
            tolerance=tolerance,
            orientation_tolerance=policy.orientation_tolerance_degrees,
            parent_conflict=parent_conflict,
        )
    if len(inliers) < 2:
        winner = max(candidates, key=lambda row: (_weight(row), row.created_at, str(row.id)))
        return winner, _belief_audit(
            method="outlier_conflict_select_highest_confidence",
            selected=winner,
            candidates=all_candidates,
            inliers=[winner],
            position=_position(winner),
            tolerance=tolerance,
            orientation_tolerance=policy.orientation_tolerance_degrees,
            parent_conflict=parent_conflict,
        )

    position = _weighted_mean(inliers)
    orientation = _weighted_quaternion(inliers)
    confidence = sum(_weight(row) * _weight(row) for row in inliers) / sum(
        _weight(row) for row in inliers
    )
    candidate_fingerprints = sorted(row.claim_fingerprint or str(row.id) for row in all_candidates)
    included_fingerprints = sorted(row.claim_fingerprint or str(row.id) for row in inliers)
    digest = hashlib.sha256(
        json.dumps(
            {
                "schema": BELIEF_SCHEMA,
                "method": "robust_weighted_consensus",
                "tolerance_m": tolerance,
                "orientation_tolerance_degrees": policy.orientation_tolerance_degrees,
                "candidate_claim_fingerprints": candidate_fingerprints,
                "included_claim_fingerprints": included_fingerprints,
            },
            separators=(",", ":"),
            sort_keys=True,
        ).encode()
    ).hexdigest()
    template = max(inliers, key=lambda row: (row.observed_at, _weight(row), str(row.id)))
    derived = SpatialFrameTransform(
        **{
            **template.model_dump(),
            "id": uuid.uuid5(BELIEF_NAMESPACE, digest),
            "x_m": position[0],
            "y_m": position[1],
            "z_m": position[2],
            "qx": orientation[0],
            "qy": orientation[1],
            "qz": orientation[2],
            "qw": orientation[3],
            "confidence": confidence,
            # Do not inherit one source's distribution onto a multi-source estimate.
            # A future correlated-estimator contract must publish its own covariance.
            "uncertainty": None,
            "claim_fingerprint": digest,
            "source_locator": {
                "kind": "spatial_belief",
                "method": "robust_weighted_consensus",
                "evidence_digest": digest,
                "evidence_count": len(all_candidates),
                "included_evidence_count": len(inliers),
            },
        }
    )
    return derived, _belief_audit(
        method="robust_weighted_consensus",
        selected=derived,
        candidates=all_candidates,
        inliers=inliers,
        position=position,
        tolerance=tolerance,
        orientation_tolerance=policy.orientation_tolerance_degrees,
        parent_conflict=parent_conflict,
    )


def _policy(model: SiteModelVersion) -> SpatialBeliefPolicy:
    raw = (model.manifest or {}).get("spatial_belief_policy") or {}
    if not isinstance(raw, dict):
        raise ValueError("site-model spatial_belief_policy must be an object")
    window_ms = _bounded_number(raw, "fusion_window_ms", DEFAULT_FUSION_WINDOW_MS, 1, 10_000)
    absolute = _bounded_number(
        raw, "absolute_tolerance_m", DEFAULT_ABSOLUTE_TOLERANCE_M, 0.001, 100.0
    )
    relative = _bounded_number(raw, "relative_tolerance", DEFAULT_RELATIVE_TOLERANCE, 0.0, 100.0)
    orientation = _bounded_number(
        raw,
        "orientation_tolerance_degrees",
        DEFAULT_ORIENTATION_TOLERANCE_DEGREES,
        0.1,
        180.0,
    )
    return SpatialBeliefPolicy(
        fusion_window=timedelta(milliseconds=window_ms),
        absolute_tolerance_m=absolute,
        relative_tolerance=relative,
        orientation_tolerance_degrees=orientation,
    )


def _bounded_number(
    raw: dict[str, Any], key: str, default: float, minimum: float, maximum: float
) -> float:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"site-model spatial belief {key} must be numeric")
    number = float(value)
    if not math.isfinite(number) or not minimum <= number <= maximum:
        raise ValueError(f"site-model spatial belief {key} is outside supported bounds")
    return number


def _latest_per_source(claims: list[SpatialFrameTransform]) -> list[SpatialFrameTransform]:
    latest: dict[str, SpatialFrameTransform] = {}
    for claim in claims:
        latest.setdefault(_source_key(claim), claim)
    return list(latest.values())


def _source_key(claim: SpatialFrameTransform) -> str:
    locator = claim.source_locator or {}
    observer = locator.get("observer_entity_id")
    identity = locator.get("identity")
    if observer is None and isinstance(identity, dict):
        observer = identity.get("observer")
    if observer is not None:
        return f"observer:{observer}"
    return json.dumps(
        locator or {"claim": claim.claim_fingerprint or str(claim.id)}, sort_keys=True
    )


def _position(row: SpatialFrameTransform) -> tuple[float, float, float]:
    return row.x_m, row.y_m, row.z_m


def _quaternion(row: SpatialFrameTransform) -> tuple[float, float, float, float]:
    return row.qx, row.qy, row.qz, row.qw


def _weight(row: SpatialFrameTransform) -> float:
    return max(float(row.confidence) if row.confidence is not None else 0.5, 1e-6)


def _weighted_geometric_median(
    claims: list[SpatialFrameTransform],
) -> tuple[float, float, float]:
    total = sum(_weight(row) for row in claims)
    point = (
        sum(_weight(row) * row.x_m for row in claims) / total,
        sum(_weight(row) * row.y_m for row in claims) / total,
        sum(_weight(row) * row.z_m for row in claims) / total,
    )
    for _ in range(MAX_FUSION_ITERATIONS):
        distances = [(row, math.dist(point, _position(row))) for row in claims]
        exact = next((row for row, distance in distances if distance < 1e-9), None)
        if exact is not None:
            return _position(exact)
        denominator = sum(_weight(row) / distance for row, distance in distances)
        updated = (
            sum(_weight(row) * row.x_m / distance for row, distance in distances) / denominator,
            sum(_weight(row) * row.y_m / distance for row, distance in distances) / denominator,
            sum(_weight(row) * row.z_m / distance for row, distance in distances) / denominator,
        )
        if math.dist(point, updated) < 1e-9:
            return updated
        point = updated
    return point


def _weighted_mean(claims: list[SpatialFrameTransform]) -> tuple[float, float, float]:
    total = sum(_weight(row) for row in claims)
    return (
        sum(_weight(row) * row.x_m for row in claims) / total,
        sum(_weight(row) * row.y_m for row in claims) / total,
        sum(_weight(row) * row.z_m for row in claims) / total,
    )


def _weighted_quaternion(
    claims: list[SpatialFrameTransform],
) -> tuple[float, float, float, float]:
    reference = (claims[0].qx, claims[0].qy, claims[0].qz, claims[0].qw)
    total = [0.0, 0.0, 0.0, 0.0]
    for row in claims:
        quaternion = (row.qx, row.qy, row.qz, row.qw)
        if sum(left * right for left, right in zip(reference, quaternion, strict=True)) < 0:
            quaternion = (-row.qx, -row.qy, -row.qz, -row.qw)
        for index, value in enumerate(quaternion):
            total[index] += _weight(row) * value
    return normalize_quaternion((total[0], total[1], total[2], total[3]))


def _orientation_medoid(
    claims: list[SpatialFrameTransform],
) -> tuple[float, float, float, float]:
    winner = min(
        claims,
        key=lambda candidate: (
            sum(
                _weight(row) * _quaternion_angle_degrees(_quaternion(candidate), _quaternion(row))
                for row in claims
            ),
            -_weight(candidate),
            str(candidate.id),
        ),
    )
    return _quaternion(winner)


def _quaternion_angle_degrees(
    left: tuple[float, float, float, float],
    right: tuple[float, float, float, float],
) -> float:
    normalized_left = normalize_quaternion(left)
    normalized_right = normalize_quaternion(right)
    dot = abs(sum(a * b for a, b in zip(normalized_left, normalized_right, strict=True)))
    return math.degrees(2 * math.acos(max(-1.0, min(1.0, dot))))


def _selection_audit(
    method: str,
    selected: SpatialFrameTransform,
    candidates: list[SpatialFrameTransform],
) -> dict[str, Any]:
    return _belief_audit(
        method=method,
        selected=selected,
        candidates=candidates,
        inliers=[selected],
        position=_position(selected),
        tolerance=None,
        orientation_tolerance=None,
        parent_conflict=method == "parent_frame_conflict",
    )


def _belief_audit(
    *,
    method: str,
    selected: SpatialFrameTransform,
    candidates: list[SpatialFrameTransform],
    inliers: list[SpatialFrameTransform],
    position: tuple[float, float, float],
    tolerance: float | None,
    orientation_tolerance: float | None,
    parent_conflict: bool,
) -> dict[str, Any]:
    inlier_ids = {row.id for row in inliers}
    evidence: list[dict[str, Any]] = []
    for row in candidates:
        comparable = row.parent_entity_id == selected.parent_entity_id
        evidence.append(
            {
                "transform_id": str(row.id),
                "claim_fingerprint": row.claim_fingerprint,
                "source_locator": row.source_locator,
                "observed_at": row.observed_at.isoformat() if row.observed_at else None,
                "confidence": row.confidence,
                "position_m": list(_position(row)),
                "residual_m": math.dist(_position(row), position) if comparable else None,
                "orientation_residual_degrees": (
                    _quaternion_angle_degrees(_quaternion(row), _quaternion(selected))
                    if comparable
                    else None
                ),
                "included": row.id in inlier_ids,
            }
        )
    residuals = [float(row["residual_m"]) for row in evidence if row["residual_m"] is not None]
    orientation_residuals = [
        float(row["orientation_residual_degrees"])
        for row in evidence
        if row["orientation_residual_degrees"] is not None
    ]
    return {
        "schema": BELIEF_SCHEMA,
        "method": method,
        "status": "conflicted"
        if parent_conflict or len(inliers) < len(candidates)
        else "corroborated",
        "selected_transform_id": str(selected.id),
        "evidence_count": len(candidates),
        "included_evidence_count": len(inliers),
        "tolerance_m": tolerance,
        "orientation_tolerance_degrees": orientation_tolerance,
        "max_residual_m": max(residuals, default=0.0),
        "max_orientation_residual_degrees": max(orientation_residuals, default=0.0),
        "evidence": evidence,
    }


__all__ = ["SpatialBeliefResult", "box_geometry_dimensions", "current_frame_beliefs"]
