"""Conservative oriented-box face contact for governed spatial constraints."""

from __future__ import annotations

import math
from typing import Any, Protocol

Vector3 = tuple[float, float, float]
_FACE_AXES = {
    "x-": (0, -1.0),
    "x+": (0, 1.0),
    "y-": (1, -1.0),
    "y+": (1, 1.0),
    "z-": (2, -1.0),
    "z+": (2, 1.0),
}


class OrientedBoxLike(Protocol):
    @property
    def center(self) -> Vector3: ...

    @property
    def axes(self) -> tuple[Vector3, Vector3, Vector3]: ...

    @property
    def half_extents(self) -> Vector3: ...


def evaluate_face_contact(
    policy: dict[str, Any],
    subject: OrientedBoxLike,
    reference: OrientedBoxLike,
) -> tuple[str, dict[str, float]]:
    """Evaluate two explicitly named, opposing faces without moving either box."""

    subject_center, subject_normal, subject_tangents = _face(
        subject,
        policy["subject_face"],
    )
    reference_center, reference_normal, reference_tangents = _face(
        reference,
        policy["reference_face"],
    )
    face_delta = _subtract(subject_center, reference_center)
    plane_gap = _dot(face_delta, reference_normal)
    opposing_alignment = max(
        -1.0,
        min(1.0, _dot(subject_normal, _scale(reference_normal, -1))),
    )
    alignment_error = math.degrees(math.acos(opposing_alignment))
    overlaps = [
        _tangential_overlap(face_delta, reference_axis, reference_extent, subject_tangents)
        for reference_axis, reference_extent in reference_tangents
    ]
    minimum_overlap = min(overlaps)
    required_overlap = policy["minimum_overlap_m"]
    satisfied = (
        abs(plane_gap) <= policy["position_tolerance_m"]
        and alignment_error <= policy["angular_tolerance_deg"]
        and minimum_overlap + policy["position_tolerance_m"] >= required_overlap
    )
    return ("satisfied" if satisfied else "violated"), {
        "face_plane_gap_m": plane_gap,
        "normal_alignment_error_deg": alignment_error,
        "minimum_tangential_overlap_m": minimum_overlap,
        "required_overlap_m": required_overlap,
    }


def _tangential_overlap(
    face_delta: Vector3,
    reference_axis: Vector3,
    reference_extent: float,
    subject_tangents: tuple[tuple[Vector3, float], ...],
) -> float:
    subject_offset = _dot(face_delta, reference_axis)
    subject_radius = sum(
        extent * abs(_dot(axis, reference_axis)) for axis, extent in subject_tangents
    )
    return min(reference_extent, subject_offset + subject_radius) - max(
        -reference_extent,
        subject_offset - subject_radius,
    )


def _face(
    box: OrientedBoxLike,
    name: str,
) -> tuple[Vector3, Vector3, tuple[tuple[Vector3, float], ...]]:
    axis_index, sign = _FACE_AXES[name]
    normal = _scale(box.axes[axis_index], sign)
    center = _add(box.center, _scale(normal, box.half_extents[axis_index]))
    tangents = tuple(
        (axis, extent)
        for index, (axis, extent) in enumerate(
            zip(box.axes, box.half_extents, strict=True)
        )
        if index != axis_index
    )
    return center, normal, tangents


def _dot(left: Vector3, right: Vector3) -> float:
    return sum(a * b for a, b in zip(left, right, strict=True))


def _add(left: Vector3, right: Vector3) -> Vector3:
    return tuple(a + b for a, b in zip(left, right, strict=True))  # type: ignore[return-value]


def _subtract(left: Vector3, right: Vector3) -> Vector3:
    return tuple(a - b for a, b in zip(left, right, strict=True))  # type: ignore[return-value]


def _scale(vector: Vector3, scalar: float) -> Vector3:
    return tuple(value * scalar for value in vector)  # type: ignore[return-value]


__all__ = ["evaluate_face_contact"]
