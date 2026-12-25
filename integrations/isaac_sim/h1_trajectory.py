"""Governed entity-frame trajectory sampling for Isaac H1 navigation."""

from __future__ import annotations

import math
from typing import Any

try:
    from .h1_pose_alignment import quaternion_multiply_xyzw
    from .joint_motion import first_row
except ImportError:
    from h1_pose_alignment import quaternion_multiply_xyzw
    from joint_motion import first_row


def robot_pose(robot: Any) -> tuple[list[float], list[float]]:
    positions, orientations = robot.get_world_poses()
    position = first_row(positions, label="H1 observed position")
    orientation_wxyz = first_row(orientations, label="H1 observed orientation")
    norm = math.sqrt(sum(component * component for component in orientation_wxyz))
    if norm < 1e-9:
        raise RuntimeError("H1 emitted a zero world orientation")
    w, x, y, z = (component / norm for component in orientation_wxyz)
    return position, [x, y, z, w]


def trajectory_sample(
    robot: Any,
    *,
    offset_seconds: float,
    position_offset_m: list[float],
    support_plane_z_m: float,
    orientation_alignment_xyzw: list[float],
) -> dict[str, Any]:
    position, orientation_xyzw = robot_pose(robot)
    aligned_position = [position[index] + position_offset_m[index] for index in range(3)]
    aligned_position[2] = support_plane_z_m
    return {
        "offset_seconds": offset_seconds,
        "position_m": aligned_position,
        "orientation_quaternion_xyzw": quaternion_multiply_xyzw(
            orientation_alignment_xyzw,
            orientation_xyzw,
        ),
    }


def append_trajectory_sample(
    samples: list[dict[str, Any]],
    sample: dict[str, Any],
) -> None:
    if samples and math.isclose(
        float(samples[-1]["offset_seconds"]),
        float(sample["offset_seconds"]),
        abs_tol=1e-9,
    ):
        samples[-1] = sample
    else:
        samples.append(sample)


__all__ = ["append_trajectory_sample", "robot_pose", "trajectory_sample"]
