"""Resolve and validate time-indexed ontology entity frame transforms."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import case, func, or_
from sqlmodel import Session, col

from backend.core.spatial.site_model_scope import site_model_child_query
from backend.models.knowledge.site_models import SiteModelVersion, SpatialFrameTransform
from backend.modules.ontology.projection.contract import (
    REVIEW_STATUS_ACCEPTED,
    REVIEW_STATUS_MANUAL_ASSERTED,
    REVIEW_STATUS_PROPOSED,
)
from backend.modules.ontology.spatial.transform_reviews import (
    apply_effective_transform_reviews,
    effective_review_status_expression,
)
from backend.modules.ontology.spatial.uncertainty import (
    PropagatedSpatialUncertainty,
    compose_uncertainty,
    transform_uncertainty,
)

MAX_FRAME_DEPTH = 64


class SpatialFrameGraphError(ValueError):
    pass


@dataclass(frozen=True)
class SpatialPose:
    position: tuple[float, float, float]
    quaternion: tuple[float, float, float, float]


@dataclass(frozen=True)
class ResolvedFramePose:
    transform: SpatialFrameTransform
    pose: SpatialPose
    frame_path: tuple[uuid.UUID, ...]
    confidence: float | None
    uncertainty: PropagatedSpatialUncertainty | None
    missing_uncertainty_transform_ids: tuple[uuid.UUID, ...]
    incompatible_uncertainty_distributions: bool


def normalize_quaternion(
    quaternion: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    if not all(math.isfinite(value) for value in quaternion):
        raise SpatialFrameGraphError("spatial orientation must contain finite values")
    length = math.sqrt(sum(value * value for value in quaternion))
    if length < 1e-9:
        raise SpatialFrameGraphError("spatial orientation quaternion cannot be zero")
    return tuple(value / length for value in quaternion)  # type: ignore[return-value]


def euler_degrees_to_quaternion(
    orientation: tuple[float, float, float],
) -> tuple[float, float, float, float]:
    if not all(math.isfinite(value) and abs(value) <= 360 for value in orientation):
        raise SpatialFrameGraphError("spatial orientation must be finite degrees")
    roll, pitch, yaw = (math.radians(value) / 2 for value in orientation)
    cr, sr = math.cos(roll), math.sin(roll)
    cp, sp = math.cos(pitch), math.sin(pitch)
    cy, sy = math.cos(yaw), math.sin(yaw)
    return normalize_quaternion(
        (
            sr * cp * cy - cr * sp * sy,
            cr * sp * cy + sr * cp * sy,
            cr * cp * sy - sr * sp * cy,
            cr * cp * cy + sr * sp * sy,
        )
    )


def quaternion_to_euler_degrees(
    quaternion: tuple[float, float, float, float],
) -> tuple[float, float, float]:
    x, y, z, w = normalize_quaternion(quaternion)
    roll = math.atan2(2 * (w * x + y * z), 1 - 2 * (x * x + y * y))
    pitch_term = max(-1.0, min(1.0, 2 * (w * y - z * x)))
    pitch = math.asin(pitch_term)
    yaw = math.atan2(2 * (w * z + x * y), 1 - 2 * (y * y + z * z))
    return tuple(math.degrees(value) for value in (roll, pitch, yaw))  # type: ignore[return-value]


def _multiply_quaternions(
    left: tuple[float, float, float, float],
    right: tuple[float, float, float, float],
) -> tuple[float, float, float, float]:
    lx, ly, lz, lw = left
    rx, ry, rz, rw = right
    return normalize_quaternion(
        (
            lw * rx + lx * rw + ly * rz - lz * ry,
            lw * ry - lx * rz + ly * rw + lz * rx,
            lw * rz + lx * ry - ly * rx + lz * rw,
            lw * rw - lx * rx - ly * ry - lz * rz,
        )
    )


def _rotate_vector(
    vector: tuple[float, float, float],
    quaternion: tuple[float, float, float, float],
) -> tuple[float, float, float]:
    x, y, z, w = quaternion
    vx, vy, vz = vector
    tx, ty, tz = (
        2 * (y * vz - z * vy),
        2 * (z * vx - x * vz),
        2 * (x * vy - y * vx),
    )
    return (
        vx + w * tx + y * tz - z * ty,
        vy + w * ty + z * tx - x * tz,
        vz + w * tz + x * ty - y * tx,
    )


def compose_pose(parent: SpatialPose, child: SpatialPose) -> SpatialPose:
    translated = _rotate_vector(child.position, parent.quaternion)
    return SpatialPose(
        position=tuple(parent.position[index] + translated[index] for index in range(3)),  # type: ignore[arg-type]
        quaternion=_multiply_quaternions(parent.quaternion, child.quaternion),
    )


def latest_frame_transforms(
    session: Session, *, model: SiteModelVersion, as_of: datetime
) -> list[SpatialFrameTransform]:
    rows = list(
        session.exec(
            _active_transform_query(model=model, as_of=as_of)
            .distinct(col(SpatialFrameTransform.child_entity_id))
            .order_by(col(SpatialFrameTransform.child_entity_id))
            .order_by(col(SpatialFrameTransform.observed_at).desc().nullslast())
            .order_by(_review_rank().desc())
            .order_by(col(SpatialFrameTransform.confidence).desc().nullslast())
            .order_by(col(SpatialFrameTransform.created_at).desc())
            .order_by(col(SpatialFrameTransform.id).desc())
        ).all()
    )
    return apply_effective_transform_reviews(session, rows)[0]


def recent_frame_transform_claims(
    session: Session,
    *,
    model: SiteModelVersion,
    as_of: datetime,
    window: timedelta,
) -> list[SpatialFrameTransform]:
    """Return static fallbacks and only each entity's latest observation window."""

    eligible = _active_transform_query(model=model, as_of=as_of).with_only_columns(
        SpatialFrameTransform.id,
        func.max(SpatialFrameTransform.observed_at)
        .over(partition_by=col(SpatialFrameTransform.child_entity_id))
        .label("latest_observed_at"),
    )
    latest = eligible.subquery()
    rows = list(
        session.exec(
            site_model_child_query(SpatialFrameTransform, model=model)
            .join(latest, latest.c.id == SpatialFrameTransform.id)
            .where(
                or_(
                    col(SpatialFrameTransform.observed_at).is_(None),
                    latest.c.latest_observed_at.is_(None),
                    col(SpatialFrameTransform.observed_at) >= latest.c.latest_observed_at - window,
                )
            )
            .order_by(col(SpatialFrameTransform.child_entity_id))
            .order_by(col(SpatialFrameTransform.observed_at).desc().nullslast())
            .order_by(_review_rank().desc())
            .order_by(col(SpatialFrameTransform.confidence).desc().nullslast())
            .order_by(col(SpatialFrameTransform.created_at).desc())
            .order_by(col(SpatialFrameTransform.id).desc())
        ).all()
    )
    return apply_effective_transform_reviews(session, rows)[0]


def _active_transform_query(*, model: SiteModelVersion, as_of: datetime):
    effective_status = effective_review_status_expression()
    return (
        site_model_child_query(SpatialFrameTransform, model=model)
        .where(
            col(SpatialFrameTransform.observed_at).is_(None)
            | (col(SpatialFrameTransform.observed_at) <= as_of)
        )
        .where(
            effective_status.in_(
                {
                    REVIEW_STATUS_MANUAL_ASSERTED,
                    REVIEW_STATUS_ACCEPTED,
                    REVIEW_STATUS_PROPOSED,
                }
            )
        )
    )


def _review_rank():
    status = effective_review_status_expression()
    return case(
        (status == REVIEW_STATUS_MANUAL_ASSERTED, 3),
        (status == REVIEW_STATUS_ACCEPTED, 2),
        else_=1,
    )


def resolve_frame_poses(
    transforms: list[SpatialFrameTransform], *, root_entity_id: uuid.UUID
) -> dict[uuid.UUID, ResolvedFramePose]:
    by_child = {row.child_entity_id: row for row in transforms}
    resolved: dict[uuid.UUID, ResolvedFramePose] = {}
    visiting: set[uuid.UUID] = set()

    def resolve(child_id: uuid.UUID, depth: int) -> ResolvedFramePose:
        if child_id in resolved:
            return resolved[child_id]
        if depth > MAX_FRAME_DEPTH:
            raise SpatialFrameGraphError("spatial frame graph exceeds the maximum depth")
        if child_id in visiting:
            raise SpatialFrameGraphError("spatial frame graph contains a cycle")
        transform = by_child.get(child_id)
        if transform is None:
            raise SpatialFrameGraphError("spatial frame is disconnected from the site model")
        visiting.add(child_id)
        local_pose = SpatialPose(
            position=(transform.x_m, transform.y_m, transform.z_m),
            quaternion=normalize_quaternion(
                (transform.qx, transform.qy, transform.qz, transform.qw)
            ),
        )
        local_uncertainty = transform_uncertainty(transform.id, transform.uncertainty)
        local_missing = () if local_uncertainty is not None else (transform.id,)
        if transform.parent_entity_id == root_entity_id:
            result = ResolvedFramePose(
                transform=transform,
                pose=local_pose,
                frame_path=(child_id, root_entity_id),
                confidence=transform.confidence,
                uncertainty=local_uncertainty,
                missing_uncertainty_transform_ids=local_missing,
                incompatible_uncertainty_distributions=False,
            )
        else:
            parent = resolve(transform.parent_entity_id, depth + 1)
            confidences = [
                value for value in (transform.confidence, parent.confidence) if value is not None
            ]
            result = ResolvedFramePose(
                transform=transform,
                pose=compose_pose(parent.pose, local_pose),
                frame_path=(child_id, *parent.frame_path),
                confidence=min(confidences) if confidences else None,
                uncertainty=(
                    compose_uncertainty(
                        parent.uncertainty,
                        local_uncertainty,
                        parent_position=parent.pose.position,
                        parent_quaternion=parent.pose.quaternion,
                    )
                    if parent.uncertainty is not None and local_uncertainty is not None
                    else None
                ),
                missing_uncertainty_transform_ids=(
                    *parent.missing_uncertainty_transform_ids,
                    *local_missing,
                ),
                incompatible_uncertainty_distributions=(
                    parent.incompatible_uncertainty_distributions
                    or (
                        parent.uncertainty is not None
                        and local_uncertainty is not None
                        and parent.uncertainty.distribution != local_uncertainty.distribution
                    )
                ),
            )
        visiting.remove(child_id)
        resolved[child_id] = result
        return result

    for entity_id in by_child:
        resolve(entity_id, 0)
    return resolved


__all__ = [
    "ResolvedFramePose",
    "SpatialFrameGraphError",
    "SpatialPose",
    "compose_pose",
    "euler_degrees_to_quaternion",
    "latest_frame_transforms",
    "normalize_quaternion",
    "quaternion_to_euler_degrees",
    "resolve_frame_poses",
]
