"""Bind governed GLB visual nodes to corresponding Isaac USD rigid links."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from typing import Any

try:
    from .spatial_visual_evidence import LocalNodePose
except ImportError:
    from spatial_visual_evidence import LocalNodePose


class IsaacVisualNodeReader:
    def __init__(
        self,
        *,
        stage: Any,
        usd_geom: Any,
        usd_physics: Any,
        root_prim_path: str,
        visual_node_paths: Sequence[Sequence[str]],
        rigid_prim_type: Any | None = None,
        read_root_pose: Callable[[], tuple[list[float], list[float]]] | None = None,
    ) -> None:
        root = stage.GetPrimAtPath(root_prim_path)
        if not root or not root.IsValid():
            raise ValueError(f"Isaac visual root is unavailable: {root_prim_path}")
        self._root = root
        self._usd_geom = usd_geom
        self._prims: dict[tuple[str, ...], Any] = {}
        for raw_path in visual_node_paths:
            path = tuple(raw_path)
            anchors = [
                index
                for index, segment in enumerate(path)
                if segment.casefold() == root.GetName().casefold()
            ]
            if len(anchors) > 1:
                raise ValueError("GLB visual-node path has an ambiguous Isaac root")
            relative = path[anchors[0] + 1 :] if anchors else path
            if not relative:
                continue
            prim = root
            for segment in relative:
                prim = prim.GetChild(segment)
                if not prim or not prim.IsValid():
                    break
            if prim and prim.IsValid() and prim.HasAPI(usd_physics.RigidBodyAPI):
                self._prims[path] = prim
        if not self._prims:
            raise ValueError("governed GLB nodes do not resolve to Isaac articulation links")
        if (rigid_prim_type is None) != (read_root_pose is None):
            raise ValueError("runtime visual poses require both rigid links and a root pose")
        self._read_root_pose = read_root_pose
        self._runtime_links = (
            rigid_prim_type(paths=[str(prim.GetPath()) for prim in self._prims.values()])
            if rigid_prim_type is not None
            else None
        )
        self._runtime_pose_cache: dict[tuple[str, ...], LocalNodePose] = {}

    @property
    def node_paths(self) -> tuple[tuple[str, ...], ...]:
        return tuple(self._prims)

    def read_pose(self, node_path: tuple[str, ...]) -> LocalNodePose:
        try:
            prim = self._prims[node_path]
        except KeyError as exc:
            raise ValueError("visual node is outside the bound Isaac articulation") from exc
        if self._runtime_links is not None:
            if not self._runtime_pose_cache:
                self._capture_runtime_poses()
            pose = self._runtime_pose_cache.pop(node_path)
            return pose
        relative = self._usd_geom.XformCache().ComputeRelativeTransform(prim, self._root)
        matrix = relative[0] if isinstance(relative, tuple) else relative
        translation = matrix.ExtractTranslation()
        quaternion = matrix.ExtractRotationQuat()
        imaginary = quaternion.GetImaginary()
        xyzw = (
            float(imaginary[0]),
            float(imaginary[1]),
            float(imaginary[2]),
            float(quaternion.GetReal()),
        )
        magnitude = math.sqrt(sum(component * component for component in xyzw))
        if magnitude < 1e-9:
            raise RuntimeError("Isaac visual node emitted a zero orientation")
        return LocalNodePose(
            position_m=(
                float(translation[0]),
                float(translation[1]),
                float(translation[2]),
            ),
            orientation_quaternion_xyzw=tuple(component / magnitude for component in xyzw),
        )

    def _capture_runtime_poses(self) -> None:
        if self._runtime_links is None or self._read_root_pose is None:
            raise RuntimeError("Isaac runtime visual links are unavailable")
        positions, orientations_wxyz = self._runtime_links.get_world_poses()
        position_rows = _rows(positions, width=3, label="Isaac visual link positions")
        orientation_rows = _rows(
            orientations_wxyz,
            width=4,
            label="Isaac visual link orientations",
        )
        if len(position_rows) != len(self._prims) or len(orientation_rows) != len(self._prims):
            raise RuntimeError("Isaac visual link pose count changed during replay")
        root_position, root_orientation = self._read_root_pose()
        inverse_root = (
            -root_orientation[0],
            -root_orientation[1],
            -root_orientation[2],
            root_orientation[3],
        )
        for path, position, orientation_wxyz in zip(
            self._prims,
            position_rows,
            orientation_rows,
            strict=True,
        ):
            relative_position = _rotate(
                inverse_root,
                [position[index] - root_position[index] for index in range(3)],
            )
            link_orientation = [
                orientation_wxyz[1],
                orientation_wxyz[2],
                orientation_wxyz[3],
                orientation_wxyz[0],
            ]
            relative_orientation = _normalized_quaternion(
                _multiply_quaternions(inverse_root, link_orientation)
            )
            self._runtime_pose_cache[path] = LocalNodePose(
                position_m=tuple(relative_position),
                orientation_quaternion_xyzw=tuple(relative_orientation),
            )


def _rows(value: Any, *, width: int, label: str) -> list[list[float]]:
    array = value.numpy() if hasattr(value, "numpy") else value
    if hasattr(array, "tolist"):
        array = array.tolist()
    if not isinstance(array, list) or not array:
        raise RuntimeError(f"{label} must contain rows")
    rows = [[float(component) for component in row] for row in array]
    if any(
        len(row) != width or not all(math.isfinite(component) for component in row)
        for row in rows
    ):
        raise RuntimeError(f"{label} are invalid")
    return rows


def _multiply_quaternions(left: Sequence[float], right: Sequence[float]) -> list[float]:
    lx, ly, lz, lw = left
    rx, ry, rz, rw = right
    return [
        lw * rx + lx * rw + ly * rz - lz * ry,
        lw * ry - lx * rz + ly * rw + lz * rx,
        lw * rz + lx * ry - ly * rx + lz * rw,
        lw * rw - lx * rx - ly * ry - lz * rz,
    ]


def _normalized_quaternion(value: Sequence[float]) -> list[float]:
    magnitude = math.sqrt(sum(component * component for component in value))
    if magnitude < 1e-9:
        raise RuntimeError("Isaac visual node emitted a zero orientation")
    return [component / magnitude for component in value]


def _rotate(quaternion: Sequence[float], vector: Sequence[float]) -> list[float]:
    rotated = _multiply_quaternions(
        _multiply_quaternions(quaternion, [*vector, 0.0]),
        [-quaternion[0], -quaternion[1], -quaternion[2], quaternion[3]],
    )
    return rotated[:3]


__all__ = ["IsaacVisualNodeReader"]
