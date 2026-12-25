"""Collision-aware pose planning against the active USD physics world."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence

import numpy as np


class CollisionFreePlanError(RuntimeError):
    """Raised when the synchronized motion world cannot produce a safe path."""


@dataclass(frozen=True)
class PlannedMotion:
    trajectory: Any
    waypoint_count: int
    duration_seconds: float
    controlled_joint_names: tuple[str, ...]


class CumotionScenePlanner:
    """Plan collision-aware trajectories from the articulation's measured state."""

    def __init__(
        self,
        *,
        articulation: Any,
        robot_config: Any,
        world_binding: Any,
        planner: Any,
        tool_frame: str,
        obstacle_safety_tolerance_m: float,
        maximum_velocities: Sequence[float],
        maximum_accelerations: Sequence[float],
    ) -> None:
        if not tool_frame:
            raise ValueError("cuMotion tool frame must be non-empty")
        if not 0.0 <= obstacle_safety_tolerance_m <= 0.1:
            raise ValueError("cuMotion obstacle safety tolerance must be between 0 and 0.1 meters")
        controlled = tuple(robot_config.controlled_joint_names)
        if not controlled:
            raise ValueError("cuMotion robot configuration has no controlled joints")
        if len(maximum_velocities) != len(controlled):
            raise ValueError("velocity limits must match the controlled joint count")
        if len(maximum_accelerations) != len(controlled):
            raise ValueError("acceleration limits must match the controlled joint count")
        self._articulation = articulation
        self._world_binding = world_binding
        self._planner = planner
        self._tool_frame = tool_frame
        self._obstacle_safety_tolerance_m = obstacle_safety_tolerance_m
        self._controlled = controlled
        self._maximum_velocities = np.asarray(maximum_velocities, dtype=float)
        self._maximum_accelerations = np.asarray(maximum_accelerations, dtype=float)
        indices = articulation.get_dof_indices(list(controlled)).numpy().flatten()
        self._controlled_indices = indices.astype(int)
        self._last_target_positions: list[float] | None = None
        self._last_target_indices: list[int] | None = None

    def plan_to_pose(
        self,
        *,
        position_m: Sequence[float],
        orientation_wxyz: Sequence[float] | None,
    ) -> PlannedMotion:
        position = _finite_vector(position_m, length=3, label="target position")
        base_pose = self._articulation.get_world_poses()
        world = self._world_binding.get_world_interface()
        world.update_world_to_robot_root_transforms(poses=base_pose)
        self._world_binding.synchronize_transforms()
        current = self._articulation.get_dof_positions(
            dof_indices=self._controlled_indices
        ).numpy()
        initial = current.flatten().astype(np.float64)
        if orientation_wxyz is None:
            path = self._planner.plan_to_translation_target(
                q_initial=initial,
                translation_target=position,
            )
        else:
            normalized_orientation = _normalized_quaternion(orientation_wxyz)
            path = self._planner.plan_to_pose_target(
                q_initial=initial,
                position=position,
                orientation=normalized_orientation,
            )
        if path is None:
            raise CollisionFreePlanError(
                "cuMotion found no collision-free path to the requested ontology-bound pose: "
                f"target_position_m={position.tolist()}, "
                f"target_orientation_wxyz="
                f"{None if orientation_wxyz is None else normalized_orientation.tolist()}, "
                f"initial_joint_positions={initial.tolist()}, "
                f"tool_frame={self._tool_frame!r}, "
                f"obstacle_safety_tolerance_m={self._obstacle_safety_tolerance_m}"
            )
        trajectory = path.to_minimal_time_joint_trajectory(
            max_velocities=self._maximum_velocities,
            max_accelerations=self._maximum_accelerations,
            robot_joint_space=self._articulation.dof_names,
            active_joints=list(self._controlled),
        )
        duration = float(trajectory.duration)
        if not np.isfinite(duration) or duration <= 0.0:
            raise CollisionFreePlanError("cuMotion returned an invalid trajectory duration")
        return PlannedMotion(
            trajectory=trajectory,
            waypoint_count=int(path.get_waypoints_count()),
            duration_seconds=duration,
            controlled_joint_names=self._controlled,
        )

    def apply_target(self, motion: PlannedMotion, *, time_seconds: float) -> None:
        """Apply one bounded sample of a previously planned trajectory."""
        sample_time = min(max(float(time_seconds), 0.0), motion.duration_seconds)
        target = motion.trajectory.get_target_state(sample_time)
        joints = None if target is None else target.joints
        if joints is None or joints.positions is None or joints.position_indices is None:
            raise CollisionFreePlanError("cuMotion trajectory produced no joint-position target")
        self._last_target_positions = _array_values(joints.positions, dtype=float)
        self._last_target_indices = _array_values(joints.position_indices, dtype=int)
        self._articulation.set_dof_position_targets(
            positions=joints.positions,
            dof_indices=joints.position_indices,
        )

    def maximum_joint_tracking_error(self) -> float | None:
        """Return the largest measured error from the most recently applied target."""
        if self._last_target_positions is None:
            return None
        measured = self._articulation.get_dof_positions(
            dof_indices=self._controlled_indices
        ).numpy()
        measured_positions = measured.flatten().astype(float)
        target_positions = np.asarray(self._last_target_positions, dtype=float)
        if target_positions.shape != measured_positions.shape:
            raise CollisionFreePlanError(
                "cuMotion target and measured joint vectors have different dimensions"
            )
        return float(np.max(np.abs(target_positions - measured_positions)))

    def control_diagnostics(self) -> dict[str, Any]:
        measured = self._articulation.get_dof_positions(
            dof_indices=self._controlled_indices
        ).numpy()
        measured_positions = measured.flatten().astype(float).tolist()
        target_error = self.maximum_joint_tracking_error()
        return {
            "controlled_joint_names": list(self._controlled),
            "tool_frame": self._tool_frame,
            "obstacle_safety_tolerance_m": self._obstacle_safety_tolerance_m,
            "measured_joint_positions": measured_positions,
            "last_target_positions": self._last_target_positions,
            "last_target_indices": self._last_target_indices,
            "maximum_joint_error": target_error,
        }


def create_cumotion_scene_planner(
    *,
    articulation: Any,
    robot_name: str,
    robot_prim_path: str,
    tool_frame: str,
    obstacle_safety_tolerance_m: float,
    excluded_prim_paths: Sequence[str],
    maximum_velocities: Sequence[float],
    maximum_accelerations: Sequence[float],
    visualize_debug_prims: bool = False,
) -> CumotionScenePlanner:
    """Synchronize the USD collision world and construct a cuMotion planner."""
    from isaacsim.core.experimental.objects import Cone, Cylinder, Mesh
    from isaacsim.core.utils.stage import get_current_stage
    from isaacsim.robot_motion.cumotion import (
        CumotionWorldInterface,
        GraphBasedMotionPlanner,
        load_cumotion_supported_robot,
    )
    from isaacsim.robot_motion.experimental.motion_generation import (
        ObstacleConfiguration,
        ObstacleStrategy,
        SceneQuery,
        TrackableApi,
        WorldBinding,
    )
    from pxr import Gf, UsdGeom

    robot_config = load_cumotion_supported_robot(robot_name)
    base_positions, _base_orientations = articulation.get_world_poses()
    origin = base_positions.numpy()[0]
    exclusions = list(dict.fromkeys([robot_prim_path, *excluded_prim_paths]))
    tracked = SceneQuery().get_prims_in_aabb(
        search_box_origin=origin,
        search_box_minimum=[-10.0, -10.0, -10.0],
        search_box_maximum=[10.0, 10.0, 10.0],
        tracked_api=TrackableApi.PHYSICS_COLLISION,
        exclude_prim_paths=exclusions,
    )
    _ensure_collision_scale_ops(
        tracked,
        stage=get_current_stage(),
        xformable_factory=UsdGeom.Xformable,
        identity_scale=Gf.Vec3d(1.0, 1.0, 1.0),
    )
    obstacle_strategy = ObstacleStrategy()
    for obstacle_type in (Mesh, Cone, Cylinder):
        obstacle_strategy.set_default_configuration(
            obstacle_type,
            ObstacleConfiguration("obb", obstacle_safety_tolerance_m),
        )
    world_binding = WorldBinding(
        world_interface=CumotionWorldInterface(
            visualize_debug_prims=visualize_debug_prims
        ),
        obstacle_strategy=obstacle_strategy,
        tracked_prims=tracked,
        tracked_collision_api=TrackableApi.PHYSICS_COLLISION,
    )
    world_binding.initialize()
    planner = GraphBasedMotionPlanner(
        cumotion_robot=robot_config,
        cumotion_world_interface=world_binding.get_world_interface(),
        tool_frame=tool_frame,
    )
    return CumotionScenePlanner(
        articulation=articulation,
        robot_config=robot_config,
        world_binding=world_binding,
        planner=planner,
        tool_frame=tool_frame,
        obstacle_safety_tolerance_m=obstacle_safety_tolerance_m,
        maximum_velocities=maximum_velocities,
        maximum_accelerations=maximum_accelerations,
    )


def _ensure_collision_scale_ops(
    prim_paths: Sequence[str],
    *,
    stage: Any,
    xformable_factory: Any,
    identity_scale: Any,
) -> None:
    """Satisfy WorldBinding's scale contract without rewriting authored transforms."""
    instance_roots: dict[str, Any] = {}
    for prim_path in prim_paths:
        prim = stage.GetPrimAtPath(prim_path)
        if "xformOp:scale" in prim.GetPropertyNames() or not prim.IsInstanceProxy():
            continue
        owner = prim.GetParent()
        while owner.IsValid() and not owner.IsInstance():
            owner = owner.GetParent()
        if not owner.IsValid():
            raise CollisionFreePlanError(
                f"collision prim {prim_path} is an instance proxy without an owning instance"
            )
        instance_roots[str(owner.GetPath())] = owner

    for owner_path, owner in instance_roots.items():
        if not owner.SetInstanceable(False):
            raise CollisionFreePlanError(
                f"could not de-instance collision asset {owner_path} for motion planning"
            )

    for prim_path in prim_paths:
        prim = stage.GetPrimAtPath(prim_path)
        if "xformOp:scale" in prim.GetPropertyNames():
            continue
        if prim.IsInstanceProxy():
            raise CollisionFreePlanError(
                f"collision prim {prim_path} remained an instance proxy after de-instancing"
            )
        xformable_factory(prim).AddScaleOp().Set(identity_scale)


def _finite_vector(values: Sequence[float], *, length: int, label: str) -> np.ndarray:
    result = np.asarray(values, dtype=float)
    if result.shape != (length,) or not np.all(np.isfinite(result)):
        raise ValueError(f"{label} must contain {length} finite values")
    return result


def _array_values(values: Any, *, dtype: type[float] | type[int]) -> list[Any]:
    array = values.numpy() if hasattr(values, "numpy") else values
    return np.asarray(array, dtype=dtype).flatten().tolist()


def _normalized_quaternion(values: Sequence[float]) -> np.ndarray:
    result = _finite_vector(values, length=4, label="target orientation")
    norm = float(np.linalg.norm(result))
    if norm < 1e-9:
        raise ValueError("target orientation quaternion cannot be zero")
    return result / norm


__all__ = [
    "CollisionFreePlanError",
    "CumotionScenePlanner",
    "PlannedMotion",
    "create_cumotion_scene_planner",
]
