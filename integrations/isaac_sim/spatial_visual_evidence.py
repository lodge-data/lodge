"""Bounded simulator-neutral visual evidence for Spatial outcome replay."""

from __future__ import annotations

import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Any

MAX_VISUAL_NODES = 96
MAX_VISUAL_SAMPLES = 240
MAX_CONTACT_EVENTS = 2_048


@dataclass(frozen=True)
class LocalNodePose:
    position_m: tuple[float, float, float]
    orientation_quaternion_xyzw: tuple[float, float, float, float]

    def __post_init__(self) -> None:
        values = (*self.position_m, *self.orientation_quaternion_xyzw)
        if not all(math.isfinite(value) for value in values):
            raise ValueError("visual node pose must be finite")
        magnitude = math.sqrt(sum(value * value for value in self.orientation_quaternion_xyzw))
        if abs(magnitude - 1.0) > 1e-3:
            raise ValueError("visual node orientation must be normalized")


class ArticulationEvidenceRecorder:
    """Record local link poses against an immutable GLB node manifest."""

    def __init__(
        self,
        *,
        entity_id: str,
        node_paths: Sequence[Sequence[str]],
        read_pose: Callable[[tuple[str, ...]], LocalNodePose],
    ) -> None:
        if not entity_id:
            raise ValueError("articulation evidence requires an entity identity")
        paths = tuple(tuple(path) for path in node_paths)
        if not paths or len(paths) > MAX_VISUAL_NODES or len(set(paths)) != len(paths):
            raise ValueError("articulation visual-node selection is invalid")
        if any(not _valid_node_path(path) for path in paths):
            raise ValueError("articulation visual-node path is invalid")
        self._entity_id = entity_id
        self._node_paths = paths
        self._read_pose = read_pose
        self._samples: dict[tuple[str, ...], list[dict[str, Any]]] = {path: [] for path in paths}

    @property
    def sample_count(self) -> int:
        return len(next(iter(self._samples.values())))

    def append(self, offset_seconds: float) -> None:
        if not math.isfinite(offset_seconds) or offset_seconds < 0:
            raise ValueError("articulation sample offset or count is invalid")
        replace = False
        if self.sample_count:
            previous = next(iter(self._samples.values()))[-1]["offset_seconds"]
            if offset_seconds < previous:
                raise ValueError("articulation samples must be strictly ordered")
            replace = math.isclose(offset_seconds, previous, abs_tol=1e-9)
        if not replace and self.sample_count >= MAX_VISUAL_SAMPLES:
            raise ValueError("articulation sample offset or count is invalid")
        poses = {path: self._read_pose(path) for path in self._node_paths}
        for path, pose in poses.items():
            sample = {
                "offset_seconds": offset_seconds,
                "position_m": list(pose.position_m),
                "orientation_quaternion_xyzw": list(pose.orientation_quaternion_xyzw),
            }
            if replace:
                self._samples[path][-1] = sample
            else:
                self._samples[path].append(sample)

    def as_payload(self, *, duration_seconds: float) -> dict[str, Any]:
        if self.sample_count < 2:
            raise ValueError("articulation evidence requires at least two samples")
        first = next(iter(self._samples.values()))[0]["offset_seconds"]
        final = next(iter(self._samples.values()))[-1]["offset_seconds"]
        if first != 0 or not math.isclose(final, duration_seconds, abs_tol=1e-6):
            raise ValueError("articulation evidence must span the outcome duration")
        return {
            "entity_id": self._entity_id,
            "nodes": [
                {"node_path": list(path), "samples": samples}
                for path, samples in self._samples.items()
            ],
        }


class EntityTrajectoryRecorder:
    """Record synchronized entity poses for bounded timeline replay."""

    def __init__(self, pose_readers: dict[str, Callable[[], LocalNodePose]]) -> None:
        if not pose_readers or any(not entity_id for entity_id in pose_readers):
            raise ValueError("trajectory evidence requires entity identities")
        self._pose_readers = dict(pose_readers)
        self._samples: dict[str, list[dict[str, Any]]] = {
            entity_id: [] for entity_id in pose_readers
        }

    @property
    def sample_count(self) -> int:
        return len(next(iter(self._samples.values())))

    def append(self, offset_seconds: float) -> None:
        if not math.isfinite(offset_seconds) or offset_seconds < 0:
            raise ValueError("trajectory sample offset is invalid")
        replace = False
        if self.sample_count:
            previous = next(iter(self._samples.values()))[-1]["offset_seconds"]
            if offset_seconds < previous:
                raise ValueError("trajectory samples must be ordered")
            replace = math.isclose(offset_seconds, previous, abs_tol=1e-9)
        if not replace and self.sample_count >= MAX_VISUAL_SAMPLES:
            raise ValueError("trajectory sample count exceeds the replay bound")
        poses = {entity_id: reader() for entity_id, reader in self._pose_readers.items()}
        for entity_id, pose in poses.items():
            sample = {
                "offset_seconds": offset_seconds,
                "position_m": list(pose.position_m),
                "orientation_quaternion_xyzw": list(pose.orientation_quaternion_xyzw),
            }
            if replace:
                self._samples[entity_id][-1] = sample
            else:
                self._samples[entity_id].append(sample)

    def as_payload(self, *, duration_seconds: float) -> list[dict[str, Any]]:
        if self.sample_count < 2:
            raise ValueError("trajectory evidence requires at least two samples")
        first = next(iter(self._samples.values()))[0]["offset_seconds"]
        final = next(iter(self._samples.values()))[-1]["offset_seconds"]
        if first != 0 or not math.isclose(final, duration_seconds, abs_tol=1e-6):
            raise ValueError("trajectory evidence must span the outcome duration")
        return [
            {"entity_id": entity_id, "samples": samples}
            for entity_id, samples in self._samples.items()
        ]


def spatial_contact_event(
    *,
    offset_seconds: float,
    entity_ids: tuple[str, str],
    position_m: Sequence[float],
    normal_xyz: Sequence[float] | None,
    impulse_xyz: Sequence[float] | None,
    kind: str,
) -> dict[str, Any]:
    """Normalize one measured physics report for governed replay."""

    if (
        not math.isfinite(offset_seconds)
        or offset_seconds < 0
        or len(set(entity_ids)) != 2
        or any(not entity_id for entity_id in entity_ids)
        or kind not in {"contact", "collision", "grasp", "proximity"}
    ):
        raise ValueError("spatial contact identity, time, or kind is invalid")
    position = _finite_vector(position_m, length=3, label="contact position")
    event: dict[str, Any] = {
        "offset_seconds": offset_seconds,
        "entity_ids": list(entity_ids),
        "position_m": position,
        "kind": kind,
    }
    if normal_xyz is not None:
        normal = _finite_vector(normal_xyz, length=3, label="contact normal")
        magnitude = math.sqrt(sum(component * component for component in normal))
        if magnitude > 1e-9:
            event["normal_xyz"] = [component / magnitude for component in normal]
    if impulse_xyz is not None:
        impulse = _finite_vector(impulse_xyz, length=3, label="contact impulse")
        event["impulse_newton_seconds"] = math.sqrt(
            sum(component * component for component in impulse)
        )
    return event


def _valid_node_path(path: tuple[str, ...]) -> bool:
    return (
        bool(path)
        and len(path) <= 32
        and all(
            segment and len(segment) <= 128 and segment not in {".", ".."} and "/" not in segment
            for segment in path
        )
    )


def _finite_vector(value: Sequence[float], *, length: int, label: str) -> list[float]:
    if len(value) != length:
        raise ValueError(f"{label} must contain {length} values")
    result = [float(component) for component in value]
    if not all(math.isfinite(component) for component in result):
        raise ValueError(f"{label} must be finite")
    return result


def spatial_outcome_payload(
    *,
    frame_entity_id: str,
    duration_seconds: float,
    trajectories: list[dict[str, Any]],
    articulations: list[dict[str, Any]] | None = None,
    sensor_views: list[dict[str, Any]] | None = None,
    contacts: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    visual = any((articulations, sensor_views, contacts))
    return {
        "schema": f"lodge.spatial-outcome.v{2 if visual else 1}",
        "frame_entity_id": frame_entity_id,
        "duration_seconds": duration_seconds,
        "trajectories": trajectories,
        **(
            {
                "articulations": articulations or [],
                "sensor_views": sensor_views or [],
                "contacts": contacts or [],
            }
            if visual
            else {}
        ),
    }


__all__ = [
    "ArticulationEvidenceRecorder",
    "EntityTrajectoryRecorder",
    "LocalNodePose",
    "MAX_CONTACT_EVENTS",
    "MAX_VISUAL_SAMPLES",
    "spatial_contact_event",
    "spatial_outcome_payload",
]
