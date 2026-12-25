"""Map Isaac's articulation origin back to the ontology entity frame."""

from __future__ import annotations


def quaternion_multiply_xyzw(left: list[float], right: list[float]) -> list[float]:
    lx, ly, lz, lw = left
    rx, ry, rz, rw = right
    return [
        lw * rx + lx * rw + ly * rz - lz * ry,
        lw * ry - lx * rz + ly * rw + lz * rx,
        lw * rz + lx * ry - ly * rx + lz * rw,
        lw * rw - lx * rx - ly * ry - lz * rz,
    ]


def pose_alignment(
    measured_position: list[float],
    measured_orientation_xyzw: list[float],
    canonical_position: list[float],
    canonical_orientation_xyzw: list[float],
) -> tuple[list[float], list[float]]:
    position_offset = [canonical_position[index] - measured_position[index] for index in range(3)]
    measured_inverse = [
        -measured_orientation_xyzw[0],
        -measured_orientation_xyzw[1],
        -measured_orientation_xyzw[2],
        measured_orientation_xyzw[3],
    ]
    return position_offset, quaternion_multiply_xyzw(
        canonical_orientation_xyzw,
        measured_inverse,
    )


__all__ = ["pose_alignment", "quaternion_multiply_xyzw"]
