"""Evaluate ontology-declared physical constraints against resolved box poses."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from typing import Any

from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.site_models import SiteModelEntityGeometry, SpatialFrameTransform
from backend.modules.ontology.spatial.constraint_contact import evaluate_face_contact
from backend.modules.ontology.spatial.frame_graph import (
    ResolvedFramePose,
    SpatialPose,
    resolve_frame_poses,
)

CONSTRAINT_SCHEMA = "lodge.spatial-constraint.v1"
SUPPORTED_KINDS = frozenset({"support", "containment", "separation", "contact"})
DEFAULT_POSITION_TOLERANCE_M = 0.02
DEFAULT_ANGULAR_TOLERANCE_DEG = 2.0
MAX_DISTANCE_M = 100.0
MAX_ANGLE_DEG = 180.0
_AXIS_EPSILON = 1e-9
FACE_NAMES = frozenset({"x-", "x+", "y-", "y+", "z-", "z+"})


@dataclass(frozen=True)
class OrientedBox:
    center: tuple[float, float, float]
    axes: tuple[
        tuple[float, float, float],
        tuple[float, float, float],
        tuple[float, float, float],
    ]
    half_extents: tuple[float, float, float]
    basis: str


def evaluate_spatial_constraints(
    *,
    relationships: list[EntityRelationship],
    geometries: list[SiteModelEntityGeometry],
    resolved_poses: dict[uuid.UUID, ResolvedFramePose],
) -> dict[uuid.UUID, list[dict[str, Any]]]:
    """Return constraint audits by subject entity without changing any pose."""

    geometry_by_entity = {row.entity_id: row for row in geometries}
    audits: dict[uuid.UUID, list[dict[str, Any]]] = {}
    for relationship in relationships:
        raw = (relationship.properties or {}).get("spatial_constraint")
        if raw is None:
            continue
        policy = _constraint_policy(raw)
        subject_box, subject_reason = _box(
            geometry_by_entity.get(relationship.from_entity_id),
            resolved_poses.get(relationship.from_entity_id),
        )
        reference_box, reference_reason = _box(
            geometry_by_entity.get(relationship.to_entity_id),
            resolved_poses.get(relationship.to_entity_id),
        )
        base = {
            "schema": CONSTRAINT_SCHEMA,
            "relationship_id": str(relationship.id),
            "relationship_type": relationship.relationship_type,
            "kind": policy["kind"],
            "subject_entity_id": str(relationship.from_entity_id),
            "reference_entity_id": str(relationship.to_entity_id),
            "position_tolerance_m": policy["position_tolerance_m"],
            "clearance_m": policy["clearance_m"],
            "subject_face": policy["subject_face"],
            "reference_face": policy["reference_face"],
            "angular_tolerance_deg": policy["angular_tolerance_deg"],
            "minimum_overlap_m": policy["minimum_overlap_m"],
            "subject_geometry_basis": subject_box.basis if subject_box else None,
            "reference_geometry_basis": reference_box.basis if reference_box else None,
        }
        reason = subject_reason or reference_reason
        if reason is not None:
            audit = {**base, "status": "unevaluated", "reason": reason, "metrics": {}}
        else:
            assert subject_box is not None and reference_box is not None
            status, metrics = _evaluate(policy, subject_box, reference_box)
            audit = {**base, "status": status, "reason": None, "metrics": metrics}
        audits.setdefault(relationship.from_entity_id, []).append(audit)
    for entity_audits in audits.values():
        entity_audits.sort(key=lambda row: (row["kind"], row["relationship_id"]))
    return audits


def evaluate_candidate_constraints(
    *,
    relationships: list[EntityRelationship],
    geometries: list[SiteModelEntityGeometry],
    selected_transforms: list[SpatialFrameTransform],
    candidate_transforms_by_id: dict[uuid.UUID, SpatialFrameTransform],
    belief_audits: dict[uuid.UUID, dict[str, Any]],
    root_entity_id: uuid.UUID,
) -> dict[uuid.UUID, dict[str, dict[str, Any]]]:
    """Audit every evidence-backed pose independently of the selected belief."""

    relationships_by_subject: dict[uuid.UUID, list[EntityRelationship]] = {}
    for relationship in relationships:
        if (relationship.properties or {}).get("spatial_constraint") is not None:
            relationships_by_subject.setdefault(relationship.from_entity_id, []).append(
                relationship
            )
    selected_by_child = {row.child_entity_id: row for row in selected_transforms}
    results: dict[uuid.UUID, dict[str, dict[str, Any]]] = {}
    for entity_id, belief in belief_audits.items():
        subject_relationships = relationships_by_subject.get(entity_id)
        if not subject_relationships:
            continue
        for evidence in belief.get("evidence", []):
            transform_id = uuid.UUID(evidence["transform_id"])
            candidate = candidate_transforms_by_id.get(transform_id)
            if candidate is None:
                raise ValueError("spatial belief evidence has no candidate transform")
            candidate_set = [
                candidate if child_id == entity_id else selected
                for child_id, selected in selected_by_child.items()
            ]
            resolved = resolve_frame_poses(candidate_set, root_entity_id=root_entity_id)
            audits = evaluate_spatial_constraints(
                relationships=subject_relationships,
                geometries=geometries,
                resolved_poses=resolved,
            ).get(entity_id, [])
            statuses = {row["status"] for row in audits}
            status = (
                "violated"
                if "violated" in statuses
                else "unevaluated"
                if "unevaluated" in statuses
                else "satisfied"
            )
            results.setdefault(entity_id, {})[str(transform_id)] = {
                "status": status,
                "constraints": audits,
            }
    return results


def attach_candidate_constraints(
    belief: dict[str, Any] | None,
    candidate_audits: dict[str, dict[str, Any]],
) -> dict[str, Any] | None:
    if belief is None or not candidate_audits:
        return belief
    enriched = {**belief, "evidence": [dict(row) for row in belief["evidence"]]}
    for evidence in enriched["evidence"]:
        audit = candidate_audits.get(evidence["transform_id"])
        if audit is not None:
            evidence["constraint_status"] = audit["status"]
            evidence["constraints"] = audit["constraints"]
    return enriched


def _constraint_policy(raw: Any) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("relationship spatial_constraint must be an object")
    allowed = {
        "schema",
        "kind",
        "position_tolerance_m",
        "clearance_m",
        "subject_face",
        "reference_face",
        "angular_tolerance_deg",
        "minimum_overlap_m",
    }
    unknown = sorted(set(raw) - allowed)
    if unknown:
        raise ValueError(
            "relationship spatial_constraint has unsupported fields: " + ", ".join(unknown)
        )
    if raw.get("schema") != CONSTRAINT_SCHEMA:
        raise ValueError(f"relationship spatial_constraint schema must be {CONSTRAINT_SCHEMA}")
    kind = raw.get("kind")
    if kind not in SUPPORTED_KINDS:
        raise ValueError("relationship spatial_constraint kind is unsupported")
    tolerance = _bounded_distance(raw, "position_tolerance_m", DEFAULT_POSITION_TOLERANCE_M)
    clearance = _bounded_distance(raw, "clearance_m", 0.0)
    subject_face = raw.get("subject_face")
    reference_face = raw.get("reference_face")
    angular_tolerance = _bounded_angle(
        raw,
        "angular_tolerance_deg",
        DEFAULT_ANGULAR_TOLERANCE_DEG,
    )
    minimum_overlap = _bounded_distance(raw, "minimum_overlap_m", 0.0)
    if kind != "separation" and clearance != 0.0:
        raise ValueError("relationship spatial_constraint clearance_m requires separation")
    if kind == "contact":
        if subject_face not in FACE_NAMES or reference_face not in FACE_NAMES:
            raise ValueError(
                "relationship spatial_constraint contact requires valid subject_face and "
                "reference_face"
            )
    elif subject_face is not None or reference_face is not None:
        raise ValueError(
            "relationship spatial_constraint face fields require contact"
        )
    elif "angular_tolerance_deg" in raw or "minimum_overlap_m" in raw:
        raise ValueError(
            "relationship spatial_constraint contact fields require contact"
        )
    return {
        "kind": kind,
        "position_tolerance_m": tolerance,
        "clearance_m": clearance,
        "subject_face": subject_face,
        "reference_face": reference_face,
        "angular_tolerance_deg": angular_tolerance if kind == "contact" else None,
        "minimum_overlap_m": minimum_overlap if kind == "contact" else None,
    }


def _bounded_distance(raw: dict[str, Any], key: str, default: float) -> float:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"relationship spatial_constraint {key} must be numeric")
    number = float(value)
    if not math.isfinite(number) or not 0.0 <= number <= MAX_DISTANCE_M:
        raise ValueError(f"relationship spatial_constraint {key} is outside supported bounds")
    return number


def _bounded_angle(raw: dict[str, Any], key: str, default: float) -> float:
    value = raw.get(key, default)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"relationship spatial_constraint {key} must be numeric")
    number = float(value)
    if not math.isfinite(number) or not 0.0 <= number <= MAX_ANGLE_DEG:
        raise ValueError(f"relationship spatial_constraint {key} is outside supported bounds")
    return number


def _box(
    geometry: SiteModelEntityGeometry | None,
    resolved: ResolvedFramePose | None,
) -> tuple[OrientedBox | None, str | None]:
    if geometry is None:
        return None, "entity has no bound geometry"
    if resolved is None:
        return None, "entity has no resolved pose"
    if geometry.geometry_kind == "box":
        if geometry.width_m is None or geometry.depth_m is None or geometry.height_m is None:
            return None, "box geometry has incomplete dimensions"
        dimensions = (geometry.width_m, geometry.depth_m, geometry.height_m)
        local_center = (0.0, 0.0, 0.0)
        basis = "declared_box"
    elif geometry.geometry_kind == "glb":
        values = (
            geometry.bounds_center_x_m,
            geometry.bounds_center_y_m,
            geometry.bounds_center_z_m,
            geometry.bounds_width_m,
            geometry.bounds_depth_m,
            geometry.bounds_height_m,
        )
        if any(value is None for value in values):
            return None, (
                geometry.bounds_error or "GLB geometry has no source-derived metric bounds"
            )
        center_x, center_y, center_z, width, depth, height = values
        assert center_x is not None and center_y is not None and center_z is not None
        assert width is not None and depth is not None and height is not None
        local_center = (center_x, center_y, center_z)
        dimensions = (width, depth, height)
        basis = "source_visual_aabb"
    else:
        return None, f"geometry kind {geometry.geometry_kind} has no conservative bounds"
    return (
        _oriented_box(
            resolved.pose,
            dimensions,
            local_center=local_center,
            basis=basis,
        ),
        None,
    )


def _oriented_box(
    pose: SpatialPose,
    dimensions: tuple[float, float, float],
    *,
    local_center: tuple[float, float, float] = (0.0, 0.0, 0.0),
    basis: str = "declared_box",
) -> OrientedBox:
    axes = tuple(
        _rotate_vector(unit, pose.quaternion)
        for unit in ((1.0, 0.0, 0.0), (0.0, 1.0, 0.0), (0.0, 0.0, 1.0))
    )
    half_extents = tuple(value / 2 for value in dimensions)
    rotated_center = _rotate_vector(local_center, pose.quaternion)
    center = (
        pose.position[0] + rotated_center[0],
        pose.position[1] + rotated_center[1],
        pose.position[2] + rotated_center[2],
    )
    return OrientedBox(
        center=center,
        axes=axes,  # type: ignore[arg-type]
        half_extents=half_extents,  # type: ignore[arg-type]
        basis=basis,
    )


def _evaluate(
    policy: dict[str, Any],
    subject: OrientedBox,
    reference: OrientedBox,
) -> tuple[str, dict[str, float]]:
    kind = policy["kind"]
    tolerance = policy["position_tolerance_m"]
    if kind == "support":
        local = [_reference_local(corner, reference) for corner in _corners(subject)]
        support_gap = min(point[2] for point in local) - reference.half_extents[2]
        footprint_overflow = max(
            0.0,
            max(abs(point[0]) - reference.half_extents[0] for point in local),
            max(abs(point[1]) - reference.half_extents[1] for point in local),
        )
        satisfied = abs(support_gap) <= tolerance and footprint_overflow <= tolerance
        return _status(satisfied), {
            "support_plane_gap_m": support_gap,
            "footprint_overflow_m": footprint_overflow,
        }
    if kind == "containment":
        local = [_reference_local(corner, reference) for corner in _corners(subject)]
        overflow = max(
            0.0,
            *(
                abs(point[index]) - reference.half_extents[index]
                for point in local
                for index in range(3)
            ),
        )
        return _status(overflow <= tolerance), {"maximum_boundary_overflow_m": overflow}
    if kind == "contact":
        return evaluate_face_contact(policy, subject, reference)
    separating_gap = _maximum_separating_gap(subject, reference)
    clearance = policy["clearance_m"]
    return _status(separating_gap + tolerance >= clearance), {
        "maximum_separating_gap_m": separating_gap,
        "required_clearance_m": clearance,
    }


def _status(satisfied: bool) -> str:
    return "satisfied" if satisfied else "violated"


def _corners(box: OrientedBox) -> list[tuple[float, float, float]]:
    corners: list[tuple[float, float, float]] = []
    for sx in (-1.0, 1.0):
        for sy in (-1.0, 1.0):
            for sz in (-1.0, 1.0):
                offset = (0.0, 0.0, 0.0)
                for axis, extent, sign in zip(
                    box.axes, box.half_extents, (sx, sy, sz), strict=True
                ):
                    offset = _add(offset, _scale(axis, extent * sign))
                corners.append(_add(box.center, offset))
    return corners


def _reference_local(
    point: tuple[float, float, float], reference: OrientedBox
) -> tuple[float, float, float]:
    delta = _subtract(point, reference.center)
    return tuple(_dot(delta, axis) for axis in reference.axes)  # type: ignore[return-value]


def _maximum_separating_gap(left: OrientedBox, right: OrientedBox) -> float:
    axes = [*left.axes, *right.axes]
    axes.extend(_cross(a, b) for a in left.axes for b in right.axes)
    center_delta = _subtract(right.center, left.center)
    gaps: list[float] = []
    for raw_axis in axes:
        length = math.sqrt(_dot(raw_axis, raw_axis))
        if length <= _AXIS_EPSILON:
            continue
        axis = _scale(raw_axis, 1 / length)
        left_radius = sum(
            extent * abs(_dot(box_axis, axis))
            for box_axis, extent in zip(left.axes, left.half_extents, strict=True)
        )
        right_radius = sum(
            extent * abs(_dot(box_axis, axis))
            for box_axis, extent in zip(right.axes, right.half_extents, strict=True)
        )
        gaps.append(abs(_dot(center_delta, axis)) - left_radius - right_radius)
    return max(gaps)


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


def _dot(left: tuple[float, float, float], right: tuple[float, float, float]) -> float:
    return sum(a * b for a, b in zip(left, right, strict=True))


def _add(
    left: tuple[float, float, float], right: tuple[float, float, float]
) -> tuple[float, float, float]:
    return tuple(a + b for a, b in zip(left, right, strict=True))  # type: ignore[return-value]


def _subtract(
    left: tuple[float, float, float], right: tuple[float, float, float]
) -> tuple[float, float, float]:
    return tuple(a - b for a, b in zip(left, right, strict=True))  # type: ignore[return-value]


def _scale(vector: tuple[float, float, float], scalar: float) -> tuple[float, float, float]:
    return tuple(value * scalar for value in vector)  # type: ignore[return-value]


def _cross(
    left: tuple[float, float, float], right: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (
        left[1] * right[2] - left[2] * right[1],
        left[2] * right[0] - left[0] * right[2],
        left[0] * right[1] - left[1] * right[0],
    )


__all__ = [
    "CONSTRAINT_SCHEMA",
    "attach_candidate_constraints",
    "evaluate_candidate_constraints",
    "evaluate_spatial_constraints",
]
