#!/usr/bin/env python3
"""Observe ontology-bound entities with an ontology-selected Isaac sensor fleet."""

from __future__ import annotations

import argparse
import hashlib
import json
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

try:
    from .evaluator_world import instantiate_physical_world
    from .line_of_sight_sensor import physx_raycast_closest, sensor_world_pose
    from .observer_runtime import ObserverFleetRuntime
    from .runtime_events import EventWriter
    from .sensor_identity import IdentityCandidateSet, apply_identity_model
    from .sensor_measurement import MeasurementDecision, apply_position_noise
    from .world_observation import world_observation
    from .world_observe_contract import parse_world_observation_spec
    from .world_scene import materialize_world_scene
except ImportError:
    from evaluator_world import instantiate_physical_world
    from line_of_sight_sensor import physx_raycast_closest, sensor_world_pose
    from observer_runtime import ObserverFleetRuntime
    from runtime_events import EventWriter
    from sensor_identity import IdentityCandidateSet, apply_identity_model
    from sensor_measurement import MeasurementDecision, apply_position_noise
    from world_observation import world_observation
    from world_observe_contract import parse_world_observation_spec
    from world_scene import materialize_world_scene

PROTOCOL_VERSION = "lodge.external-task.v1"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--request", type=Path, required=True)
    parser.add_argument("--events", type=Path, required=True)
    parser.add_argument("--headless", action="store_true")
    args, _unknown = parser.parse_known_args()
    writer = EventWriter(args.events)
    request = json.loads(args.request.read_text(encoding="utf-8"))
    if request.get("protocol_version") != PROTOCOL_VERSION:
        raise ValueError("unsupported Lodge external-task protocol")
    spec = parse_world_observation_spec(request)
    scene = materialize_world_scene(args.request)
    fleet = ObserverFleetRuntime.prepare(request, scene)
    if not fleet:
        raise ValueError("world observation requires at least one ontology-bound sensor")
    fleet.validate_frame_budget(spec.observation_frames)
    observer_ids = {observer.config.observer_entity_id for observer in fleet.observers}
    root_frame_id = str(scene.get("root_frame_entity_id") or "")
    if not root_frame_id:
        raise ValueError("world observation requires a root frame entity")

    from isaacsim import SimulationApp

    simulation_app = SimulationApp({"headless": args.headless})
    exit_code = 0
    try:
        import isaacsim.core.experimental.utils.app as app_utils
        from isaacsim.core.experimental.objects import DomeLight, GroundPlane
        from isaacsim.core.experimental.utils.stage import get_current_stage
        from isaacsim.core.simulation_manager import SimulationManager
        from isaacsim.core.version import get_version

        GroundPlane("/World/ground_plane")
        dome_light = DomeLight("/World/DomeLight")
        dome_light.set_intensities(1000)
        stage = get_current_stage()
        world_stage = instantiate_physical_world(
            stage,
            scene,
            request_path=args.request,
            excluded_entity_ids=observer_ids,
            app_utils=app_utils,
            simulation_app=simulation_app,
        )
        fleet.stage(stage, scene)
        SimulationManager.setup_simulation(dt=1.0 / 60.0, device="cpu")
        SimulationManager.get_physics_scenes()[0].set_enabled_gpu_dynamics(False)
        app_utils.play()
        app_utils.update_app(steps=20)
        raycast = physx_raycast_closest()
        visual_samples: dict[str, dict[str, Any]] = {}

        def record_visual_sample(offset_seconds: float) -> None:
            for observer in fleet.observers:
                frame = _observer_frame(scene, observer.config.observer_entity_id, observer.frame)
                origin, orientation = sensor_world_pose(
                    scene=scene,
                    config=observer.config,
                    observer_frame=observer.frame,
                )
                row = visual_samples.setdefault(
                    observer.config.observer_entity_id,
                    {
                        "trajectory": [],
                        "local_forward_xyz": list(observer.config.local_forward),
                        "views": [],
                    },
                )
                row["trajectory"].append(
                    {
                        "offset_seconds": offset_seconds,
                        "position_m": list(frame["position_m"]),
                        "orientation_quaternion_xyzw": list(frame["orientation_quaternion_xyzw"]),
                    }
                )
                row["views"].append(
                    {
                        "offset_seconds": offset_seconds,
                        "position_m": list(origin),
                        "orientation_quaternion_xyzw": list(orientation),
                        "horizontal_field_of_view_degrees": (observer.config.field_of_view_degrees),
                        "vertical_field_of_view_degrees": (
                            observer.config.coverage_ray_grid.vertical_field_of_view_degrees
                            if observer.config.coverage_ray_grid is not None
                            else observer.config.field_of_view_degrees
                        ),
                        "range_m": observer.config.max_range_m,
                    }
                )

        record_visual_sample(0.0)
        visual_interval = max(1, (spec.observation_frames + 238) // 239)

        def emit_environment(
            entity_id: str,
            prim_path: str,
            observer_entity_id: str,
            confidence: float,
            decision: MeasurementDecision,
            candidate_set: IdentityCandidateSet | None,
        ) -> None:
            observation = world_observation(
                stage,
                prim_path=prim_path,
                entity_id=entity_id,
                frame_entity_id=root_frame_id,
                observer_entity_id=observer_entity_id,
                confidence=confidence,
            )
            apply_position_noise(observation, decision.position_noise_m)
            apply_identity_model(observation, candidate_set)
            writer.emit("observation", observation=observation)

        def emit_coverage(
            observer_entity_id: str,
            ray: Any,
            confidence: float,
        ) -> None:
            writer.emit(
                "observation",
                observation={
                    "observation_kind": "coverage",
                    "frame_entity_id": root_frame_id,
                    "observer_entity_id": observer_entity_id,
                    "origin_m": list(ray.origin_m),
                    "endpoint_m": list(ray.endpoint_m),
                    "terminal_kind": ray.terminal_kind,
                    "observed_at": datetime.now(timezone.utc).isoformat(),
                    "confidence": confidence,
                },
            )

        writer.emit(
            "progress",
            stage="observing",
            detail=f"Sampling {len(fleet.observers)} ontology-bound sensor(s)",
        )
        for frame in range(1, spec.observation_frames + 1):
            simulation_app.update()
            fleet.advance(frame)
            if frame % visual_interval == 0 or frame == spec.observation_frames:
                record_visual_sample(frame / 60.0)
            fleet.sample(
                frame,
                stage=stage,
                scene=scene,
                world_stage=world_stage,
                raycast_closest=raycast,
                emit_environment=emit_environment,
                emit_coverage=emit_coverage,
            )
        fleet.validate_complete(spec.observation_frames)
        for motion in fleet.moving_observers_due(spec.observation_frames, force=True):
            writer.emit(
                "observation",
                observation=world_observation(
                    stage,
                    prim_path=motion.prim_path,
                    entity_id=motion.entity_id,
                    frame_entity_id=root_frame_id,
                ),
            )
        fleet_report = fleet.report()
        result = {
            "controller": "OntologySensorFleet",
            "isaac_version": list(get_version()),
            "physics_device": "cpu",
            "gpu_dynamics": False,
            "physics_dt_seconds": 1.0 / 60.0,
            "frames": spec.observation_frames,
            "headless": args.headless,
            "world_scene": world_stage,
            "line_of_sight_sensor": fleet_report,
            "environment_observation_count": sum(
                int(observer["emitted_observation_count"]) for observer in fleet_report
            ),
            "coverage_ray_observation_count": sum(
                int(observer["emitted_coverage_ray_count"]) for observer in fleet_report
            ),
            "spatial_outcome": {
                "schema": "lodge.spatial-outcome.v2",
                "frame_entity_id": root_frame_id,
                "duration_seconds": spec.observation_frames / 60.0,
                "trajectories": [
                    {"entity_id": entity_id, "samples": row["trajectory"]}
                    for entity_id, row in visual_samples.items()
                ],
                "articulations": [],
                "sensor_views": [
                    {
                        "observer_entity_id": entity_id,
                        "local_forward_xyz": row["local_forward_xyz"],
                        "samples": row["views"],
                    }
                    for entity_id, row in visual_samples.items()
                ],
                "contacts": [],
            },
        }
        result["output_artifacts"] = [_write_report(Path.cwd(), result)]
        writer.emit("result", detail="Ontology sensor observation completed", result=result)
        app_utils.stop()
    except Exception as exc:
        exit_code = 1
        writer.emit("error", error=str(exc), traceback=traceback.format_exc())
        raise
    finally:
        simulation_app.close(exit_code=exit_code)


def _write_report(task_root: Path, result: dict[str, Any]) -> dict[str, Any]:
    content = json.dumps(result, separators=(",", ":"), sort_keys=True).encode("utf-8")
    output = task_root / "outputs" / "task-report.json"
    output.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    output.write_bytes(content)
    return {
        "name": "task-report.json",
        "path": "outputs/task-report.json",
        "filename": "task-report.json",
        "content_type": "application/json",
        "size_bytes": len(content),
        "sha256": hashlib.sha256(content).hexdigest(),
    }


def _observer_frame(
    scene: dict[str, Any],
    entity_id: str,
    runtime_frame: dict[str, list[float]] | None,
) -> dict[str, list[float]]:
    if runtime_frame is not None:
        return runtime_frame
    matches = [
        entity.get("frame")
        for entity in scene.get("entities", [])
        if isinstance(entity, dict) and entity.get("id") == entity_id
    ]
    if len(matches) != 1 or not isinstance(matches[0], dict):
        raise ValueError("sensor-view observer is missing from the frozen scene")
    frame = matches[0]
    position = frame.get("position_m")
    orientation = frame.get("orientation_quaternion_xyzw")
    if not isinstance(position, list) or not isinstance(orientation, list):
        raise ValueError("sensor-view observer has no resolved pose")
    return {"position_m": position, "orientation_quaternion_xyzw": orientation}


if __name__ == "__main__":
    main()
