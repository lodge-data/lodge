"""Run configured Lodge observers against ontology-bound entities in a USD stage."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Callable

try:
    from .bound_physics_stage import bound_stage_entities
    from .franka_pick_place import EventWriter, _world_observation
    from .line_of_sight_sensor import physx_raycast_closest
    from .observer_runtime import ObserverFleetRuntime
    from .sensor_identity import IdentityCandidateSet, apply_identity_model
    from .sensor_measurement import MeasurementDecision, apply_position_noise
except ImportError:
    from bound_physics_stage import bound_stage_entities  # type: ignore[no-redef]
    from franka_pick_place import EventWriter, _world_observation  # type: ignore[no-redef]
    from line_of_sight_sensor import physx_raycast_closest  # type: ignore[no-redef]
    from observer_runtime import ObserverFleetRuntime  # type: ignore[no-redef]
    from sensor_identity import (  # type: ignore[no-redef]
        IdentityCandidateSet,
        apply_identity_model,
    )
    from sensor_measurement import (  # type: ignore[no-redef]
        MeasurementDecision,
        apply_position_noise,
    )


def sample_stage_visibility(
    *,
    request: dict[str, Any],
    scene: dict[str, Any],
    stage: Any,
    frames: int,
    step: Callable[[], None],
    writer: EventWriter,
) -> dict[str, Any]:
    fleet = ObserverFleetRuntime.prepare(request, scene)
    if not fleet:
        return {"frames": 0, "observers": [], "observed_entity_ids": []}
    if any(observer.config.active_viewpoint is not None for observer in fleet.observers):
        raise ValueError("bound-stage observation currently requires fixed observer placements")
    entity_ids = [str(entity.get("id")) for entity in scene.get("entities", [])]
    world_stage = {"instantiated_entities": bound_stage_entities(stage, entity_ids)}
    if not world_stage["instantiated_entities"]:
        raise ValueError("physics scene contains no ontology-bound observable entities")
    root_frame = str(scene.get("root_frame_entity_id") or "")
    if not root_frame:
        raise ValueError("bound-stage observation requires a root frame entity")
    observed_by: dict[str, set[str]] = defaultdict(set)

    def emit_environment(
        entity_id: str,
        prim_path: str,
        observer_entity_id: str,
        confidence: float,
        decision: MeasurementDecision,
        candidate_set: IdentityCandidateSet | None,
    ) -> None:
        observation = _world_observation(
            stage,
            prim_path=prim_path,
            entity_id=entity_id,
            frame_entity_id=root_frame,
            observer_entity_id=observer_entity_id,
            confidence=confidence,
        )
        apply_position_noise(observation, decision.position_noise_m)
        apply_identity_model(observation, candidate_set)
        if candidate_set is None:
            observed_by[observer_entity_id].add(entity_id)
        writer.emit("observation", observation=observation)

    raycast = physx_raycast_closest()
    for frame in range(1, frames + 1):
        step()
        fleet.sample(
            frame,
            stage=stage,
            scene=scene,
            world_stage=world_stage,
            raycast_closest=raycast,
            emit_environment=emit_environment,
        )
    return {
        "frames": frames,
        "observers": fleet.report(),
        "observed_entity_ids": sorted(
            {entity_id for entity_ids in observed_by.values() for entity_id in entity_ids}
        ),
        "observed_entity_ids_by_observer": {
            observer_id: sorted(entity_ids)
            for observer_id, entity_ids in sorted(observed_by.items())
        },
    }


__all__ = ["sample_stage_visibility"]
