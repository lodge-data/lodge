"""Bounded multi-observer execution for one ontology-authored Isaac task."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

try:
    from .active_viewpoint import PlannedViewpoint, plan_active_viewpoint
    from .coverage_sensor import CoverageRay, coverage_rays
    from .line_of_sight_sensor import (
        MAX_TARGET_CHECKS_PER_TASK,
        LineOfSightSensorConfig,
        sensor_configs,
        sensor_world_pose,
        visible_entity_prim_paths,
    )
    from .observer_motion import ObserverMotion, stage_observer_motion
    from .sensor_identity import IdentityCandidateSet
    from .sensor_measurement import MeasurementDecision, measurement_decision
except ImportError:
    from active_viewpoint import PlannedViewpoint, plan_active_viewpoint  # type: ignore[no-redef]
    from coverage_sensor import CoverageRay, coverage_rays  # type: ignore[no-redef]
    from line_of_sight_sensor import (  # type: ignore[no-redef]
        MAX_TARGET_CHECKS_PER_TASK,
        LineOfSightSensorConfig,
        sensor_configs,
        sensor_world_pose,
        visible_entity_prim_paths,
    )
    from observer_motion import ObserverMotion, stage_observer_motion  # type: ignore[no-redef]
    from sensor_identity import IdentityCandidateSet  # type: ignore[no-redef]
    from sensor_measurement import (  # type: ignore[no-redef]
        MeasurementDecision,
        measurement_decision,
    )

MAX_COVERAGE_RAYS_PER_TASK = 10_000


class _Digest(Protocol):
    def update(self, value: bytes) -> None: ...

    def hexdigest(self) -> str: ...


@dataclass
class ObserverRuntime:
    config: LineOfSightSensorConfig
    plan: PlannedViewpoint | None
    motion: ObserverMotion | None = None
    frame: dict[str, list[float]] | None = None
    sample_count: int = 0
    target_check_count: int = 0
    measurement_candidate_count: int = 0
    emitted_observation_count: int = 0
    dropped_observation_count: int = 0
    emitted_coverage_ray_count: int = 0
    ambiguous_observation_count: int = 0
    visible_environment_ids: set[str] = field(default_factory=set)
    dropped_measurements_digest: _Digest = field(default_factory=hashlib.sha256, repr=False)
    visibility_diagnostics: dict[str, Any] = field(default_factory=dict)


class ObserverFleetRuntime:
    def __init__(self, observers: list[ObserverRuntime]):
        self.observers = observers

    @classmethod
    def prepare(
        cls, request: dict[str, Any], scene: dict[str, Any]
    ) -> ObserverFleetRuntime:
        return cls(
            [
                ObserverRuntime(
                    config=config,
                    plan=plan_active_viewpoint(scene, config),
                )
                for config in sensor_configs(request, scene)
            ]
        )

    def stage(self, stage: Any, scene: dict[str, Any]) -> None:
        for observer in self.observers:
            if observer.plan is not None:
                observer.motion = stage_observer_motion(
                    stage,
                    scene,
                    observer.config,
                    observer.plan,
                )

    def validate_frame_budget(self, max_steps: int) -> None:
        if any(
            observer.plan is not None and observer.plan.motion_frames > max_steps
            for observer in self.observers
        ):
            raise ValueError("active observer motion cannot exceed the task frame budget")
        coverage_ray_count = sum(
            (max_steps // observer.config.sample_interval_frames)
            * observer.config.coverage_ray_grid.ray_count
            for observer in self.observers
            if observer.config.coverage_ray_grid is not None
        )
        if coverage_ray_count > MAX_COVERAGE_RAYS_PER_TASK:
            raise ValueError(
                f"coverage sensing cannot exceed {MAX_COVERAGE_RAYS_PER_TASK} rays per task"
            )

    def advance(self, frame: int) -> None:
        for observer in self.observers:
            if observer.motion is not None:
                observer.frame = observer.motion.apply(frame)

    def sample(
        self,
        frame: int,
        *,
        stage: Any,
        scene: dict[str, Any],
        world_stage: dict[str, Any],
        additional_targets: tuple[dict[str, str], ...] = (),
        raycast_closest: Callable[
            [tuple[float, float, float], tuple[float, float, float], float], object
        ],
        emit_environment: Callable[
            [str, str, str, float, MeasurementDecision, IdentityCandidateSet | None], None
        ],
        emit_coverage: Callable[[str, CoverageRay, float], None] | None = None,
    ) -> None:
        sensor_world_stage = {
            **world_stage,
            "instantiated_entities": [
                *world_stage["instantiated_entities"],
                *additional_targets,
            ],
        }
        target_count = len(sensor_world_stage["instantiated_entities"])
        for observer in self.observers:
            if frame % observer.config.sample_interval_frames != 0:
                continue
            if self.target_check_count + target_count > MAX_TARGET_CHECKS_PER_TASK:
                raise RuntimeError(
                    "line-of-sight sensors exceeded the per-task target-check budget"
                )
            observer.target_check_count += target_count
            observer.sample_count += 1
            if observer.config.coverage_ray_grid is not None:
                if emit_coverage is None:
                    raise RuntimeError("coverage sensing requires a coverage evidence emitter")
                origin, orientation = sensor_world_pose(
                    scene=scene,
                    config=observer.config,
                    observer_frame=observer.frame,
                )
                measured_rays = coverage_rays(
                    origin_m=origin,
                    orientation_quaternion_xyzw=orientation,
                    local_forward=observer.config.local_forward,
                    horizontal_field_of_view_degrees=(
                        observer.config.field_of_view_degrees
                    ),
                    max_range_m=observer.config.max_range_m,
                    grid=observer.config.coverage_ray_grid,
                    raycast_closest=raycast_closest,
                )
                for ray in measured_rays:
                    emit_coverage(
                        observer.config.observer_entity_id,
                        ray,
                        observer.config.confidence,
                    )
                observer.emitted_coverage_ray_count += len(measured_rays)
            for entity_id, prim_path in visible_entity_prim_paths(
                stage,
                scene=scene,
                world_stage=sensor_world_stage,
                config=observer.config,
                observer_frame=observer.frame,
                raycast_closest=raycast_closest,
                diagnostics=observer.visibility_diagnostics,
            ):
                observer.measurement_candidate_count += 1
                candidate_set = observer.config.identity_model.candidate_set_for(entity_id)
                measurement_identity = (
                    f"detection:{candidate_set.detection_id}"
                    if candidate_set is not None
                    else entity_id
                )
                decision = measurement_decision(
                    observer.config.measurement_model,
                    observer_entity_id=observer.config.observer_entity_id,
                    sample_sequence=observer.sample_count,
                    entity_id=measurement_identity,
                )
                if decision.dropped:
                    observer.dropped_observation_count += 1
                    observer.dropped_measurements_digest.update(
                        f"{observer.sample_count}\0{measurement_identity}\n".encode("utf-8")
                    )
                    continue
                observer.emitted_observation_count += 1
                if candidate_set is None:
                    observer.visible_environment_ids.add(entity_id)
                else:
                    observer.ambiguous_observation_count += 1
                emit_environment(
                    entity_id,
                    prim_path,
                    observer.config.observer_entity_id,
                    observer.config.confidence,
                    decision,
                    candidate_set,
                )

    @property
    def target_check_count(self) -> int:
        return sum(observer.target_check_count for observer in self.observers)

    def moving_observers_due(self, frame: int, *, force: bool = False) -> list[ObserverMotion]:
        return [
            observer.motion
            for observer in self.observers
            if observer.motion is not None
            and (force or frame <= observer.motion.plan.motion_frames)
        ]

    def validate_complete(self, frame: int) -> None:
        if any(
            observer.motion is not None and frame < observer.motion.plan.motion_frames
            for observer in self.observers
        ):
            raise RuntimeError("task ended before active observer motion completed")

    def report(self) -> list[dict[str, Any]]:
        return [
            {
                "observer_entity_id": observer.config.observer_entity_id,
                "field_of_view_degrees": observer.config.field_of_view_degrees,
                "max_range_m": observer.config.max_range_m,
                "sample_interval_frames": observer.config.sample_interval_frames,
                "confidence": observer.config.confidence,
                "sample_count": observer.sample_count,
                "target_check_count": observer.target_check_count,
                "target_check_limit": MAX_TARGET_CHECKS_PER_TASK,
                "measurement_candidate_count": observer.measurement_candidate_count,
                "emitted_observation_count": observer.emitted_observation_count,
                "emitted_coverage_ray_count": observer.emitted_coverage_ray_count,
                "coverage_ray_grid": (
                    {
                        "horizontal_ray_count": (
                            observer.config.coverage_ray_grid.horizontal_ray_count
                        ),
                        "vertical_field_of_view_degrees": (
                            observer.config.coverage_ray_grid.vertical_field_of_view_degrees
                        ),
                        "vertical_ray_count": (
                            observer.config.coverage_ray_grid.vertical_ray_count
                        ),
                    }
                    if observer.config.coverage_ray_grid is not None
                    else None
                ),
                "dropped_observation_count": observer.dropped_observation_count,
                "ambiguous_observation_count": observer.ambiguous_observation_count,
                "dropped_measurements_sha256": (
                    observer.dropped_measurements_digest.hexdigest()
                ),
                "measurement_model": observer.config.measurement_model.report(),
                "identity_model": observer.config.identity_model.report(),
                "observed_environment_entity_ids": sorted(
                    observer.visible_environment_ids
                ),
                "active_viewpoint": _public_viewpoint_report(observer),
                "identity_assumption": (
                    "configured_candidate_sets"
                    if observer.config.identity_model.candidate_sets
                    else "externally_resolvable"
                ),
                "raycast_query": "physx_closest_hit",
                "visibility_diagnostics": observer.visibility_diagnostics,
            }
            for observer in self.observers
        ]

    def __bool__(self) -> bool:
        return bool(self.observers)


def _public_viewpoint_report(observer: ObserverRuntime) -> dict[str, Any] | None:
    if observer.plan is None:
        return None
    report = observer.plan.report()
    visible_ids = set(observer.plan.visible_target_entity_ids)
    ambiguous_sets = observer.config.identity_model.candidate_sets
    ambiguous_ids = {
        candidate.entity_id for row in ambiguous_sets for candidate in row.candidates
    }
    report["visible_target_entity_ids"] = sorted(visible_ids - ambiguous_ids)
    report["visible_target_detection_ids"] = sorted(
        row.detection_id
        for row in ambiguous_sets
        if any(candidate.entity_id in visible_ids for candidate in row.candidates)
    )
    return report


__all__ = ["ObserverFleetRuntime", "ObserverRuntime"]
