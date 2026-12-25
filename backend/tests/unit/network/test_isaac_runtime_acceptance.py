from __future__ import annotations

import copy
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pytest

from backend.modules.ontology.operations.external_task_protocol import (
    ExternalTaskAmbiguousObservation,
    ExternalTaskStatus,
)
from integrations.isaac_sim import validate_runtime
from integrations.isaac_sim.acceptance_evaluator_world import (
    PHYSICAL_ENVIRONMENT_POSITION_M,
)
from integrations.isaac_sim.acceptance_world_inputs import stage_acceptance_world_inputs
from integrations.isaac_sim.active_viewpoint import plan_active_viewpoint
from integrations.isaac_sim.franka_pick_place import (
    _box_dimensions,
    _compensated_target_position,
    _normalized_quaternion_xyzw,
)
from integrations.isaac_sim.line_of_sight_sensor import sensor_configs
from integrations.isaac_sim.validate_runtime import (
    ENVIRONMENT_ID,
    ITEM_ID,
    MESH_ENVIRONMENT_ID,
    OBSERVER_ID,
    RESOURCE_ID,
    SECONDARY_OBSERVER_ID,
    acceptance_request,
    expected_item_resting_position,
    validate_events,
)
from integrations.isaac_sim.world_scene import materialize_world_scene


def _events(*, item_position: list[float] | None = None, version: str = "6.0.1") -> list[dict]:
    def observation(
        entity_id: str,
        position: list[float],
        *,
        observer_id: str | None = None,
    ) -> dict:
        payload = {
            "kind": "observation",
            "observation": {
                "entity_id": entity_id,
                "frame_entity_id": "20000000-0000-4000-8000-000000000004",
                "position_m": position,
                "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                "observed_at": datetime.now(timezone.utc).isoformat(),
                "confidence": 1.0,
            },
        }
        if entity_id == ENVIRONMENT_ID:
            payload["observation"]["observer_entity_id"] = observer_id
        return payload

    def sensor_result(observer_id: str, interval: int) -> dict:
        ambiguous = observer_id == validate_runtime.OBSERVER_ID
        identity_model = (
            {
                "kind": "configured_candidate_sets_v1",
                "candidate_sets": [
                    {
                        "detection_id": "primary-environment-track",
                        "candidates": [
                            {"entity_id": ENVIRONMENT_ID, "likelihood": 0.55},
                            {"entity_id": MESH_ENVIRONMENT_ID, "likelihood": 0.45},
                        ],
                    }
                ],
            }
            if ambiguous
            else {"kind": "none", "candidate_sets": []}
        )
        return {
            "observer_entity_id": observer_id,
            "field_of_view_degrees": 30.0,
            "max_range_m": 2.0,
            "sample_interval_frames": interval,
            "confidence": 0.92,
            "sample_count": 10,
            "target_check_count": 20,
            "target_check_limit": 100_000,
            "measurement_candidate_count": 2,
            "emitted_observation_count": 1,
            "dropped_observation_count": 1,
            "ambiguous_observation_count": 1 if ambiguous else 0,
            "dropped_measurements_sha256": "c" * 64,
            "measurement_model": {
                "kind": "deterministic_bounded_uniform_v1",
                "seed": 1701 if interval == 30 else 2903,
                "dropout_probability": 0.2 if interval == 30 else 0.35,
                "position_noise_max_m": 0.015 if interval == 30 else 0.03,
            },
            "identity_model": identity_model,
            "observed_environment_entity_ids": [] if ambiguous else [ENVIRONMENT_ID],
            "identity_assumption": (
                "configured_candidate_sets" if ambiguous else "externally_resolvable"
            ),
            "raycast_query": "physx_closest_hit",
            "active_viewpoint": {
                "candidate_count": 8,
                "candidate_index": 4,
                "motion_frames": 30,
                "motion_model": "kinematic_straight_line_belief_box_screened",
                "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                "planning_input_sha256": "b" * 64,
                "planning_source": "frozen_world_snapshot",
                "position_m": [-0.1, -0.65, 0.3],
                "visible_target_entity_ids": [] if ambiguous else [ENVIRONMENT_ID],
                "visible_target_detection_ids": (
                    ["primary-environment-track"] if ambiguous else []
                ),
            },
        }

    return [
        {"kind": "progress", "stage": "physics"},
        observation(RESOURCE_ID, [0.0, 0.0, 0.0]),
        observation(ITEM_ID, item_position or [-0.3, 0.2, 0.08575]),
        {
            "kind": "observation",
            "observation": {
                "observation_kind": "ambiguous",
                "detection_id": "primary-environment-track",
                "identity_candidates": [
                    {"entity_id": ENVIRONMENT_ID, "likelihood": 0.55},
                    {"entity_id": MESH_ENVIRONMENT_ID, "likelihood": 0.45},
                ],
                "frame_entity_id": "20000000-0000-4000-8000-000000000004",
                "observer_entity_id": validate_runtime.OBSERVER_ID,
                "position_m": [
                    PHYSICAL_ENVIRONMENT_POSITION_M[0] + 0.01,
                    PHYSICAL_ENVIRONMENT_POSITION_M[1] - 0.005,
                    PHYSICAL_ENVIRONMENT_POSITION_M[2] + 0.002,
                ],
                "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                "observed_at": datetime.now(timezone.utc).isoformat(),
                "confidence": 1.0,
            },
        },
        observation(
            ENVIRONMENT_ID,
            [
                PHYSICAL_ENVIRONMENT_POSITION_M[0] - 0.02,
                PHYSICAL_ENVIRONMENT_POSITION_M[1] + 0.01,
                PHYSICAL_ENVIRONMENT_POSITION_M[2] - 0.01,
            ],
            observer_id=validate_runtime.SECONDARY_OBSERVER_ID,
        ),
        observation(validate_runtime.OBSERVER_ID, [-0.1, -0.65, 0.3]),
        observation(validate_runtime.SECONDARY_OBSERVER_ID, [-0.1, -0.65, 0.3]),
        {
            "kind": "result",
            "result": {
                "controller": "FrankaPickPlace",
                "isaac_version": [version],
                "frames": 300,
                "physics_device": "cpu",
                "gpu_dynamics": False,
                "headless": True,
                "world_scene": {
                    "site_model_prim_path": "/World/LodgeWorld/ObservedSiteModel",
                    "instantiated_entities": [
                        {"entity_id": ENVIRONMENT_ID},
                        {"entity_id": MESH_ENVIRONMENT_ID},
                    ],
                    "static_collider_count": 2,
                    "evaluator_world": {
                        "world_id": "isaac-acceptance-hidden-world",
                        "sha256": "a" * 64,
                        "entity_override_count": 2,
                        "applied_entity_override_count": 1,
                        "identity_assumption": "externally_resolvable",
                    },
                },
                "line_of_sight_sensor": [
                    sensor_result(validate_runtime.OBSERVER_ID, 30),
                    sensor_result(validate_runtime.SECONDARY_OBSERVER_ID, 20),
                ],
            },
        },
    ]


def test_runtime_acceptance_requires_real_isaac_result_and_final_pose() -> None:
    result = validate_events(_events(), tolerance_m=0.05)

    assert result["observation_count"] == 6
    assert result["position_error_m"] == pytest.approx(0.0)


def test_runtime_observations_match_lodge_external_task_protocol() -> None:
    observations = [
        event["observation"] for event in _events() if event.get("kind") == "observation"
    ]

    status = ExternalTaskStatus(
        protocol_version="lodge.external-task.v1",
        task_id="acceptance-task",
        status="running",
        cursor=len(observations),
        observations=observations,
    )

    ambiguous = [
        row for row in status.observations if isinstance(row, ExternalTaskAmbiguousObservation)
    ]
    assert len(status.observations) == len(observations)
    assert len(ambiguous) == 1
    assert ambiguous[0].detection_id == "primary-environment-track"


def test_fixed_view_baseline_remains_blind_without_active_motion() -> None:
    request = acceptance_request(active_perception=False)
    events = copy.deepcopy(_events())
    events = [
        event
        for event in events
        if event.get("kind") != "observation"
        or (
            event["observation"].get("entity_id")
            not in {ENVIRONMENT_ID, OBSERVER_ID, SECONDARY_OBSERVER_ID}
            and not any(
                candidate.get("entity_id") == ENVIRONMENT_ID
                for candidate in event["observation"].get("identity_candidates", [])
            )
        )
    ]
    result = next(event["result"] for event in events if event.get("kind") == "result")
    for sensor in result["line_of_sight_sensor"]:
        sensor["active_viewpoint"] = None
        sensor["measurement_candidate_count"] = 0
        sensor["emitted_observation_count"] = 0
        sensor["dropped_observation_count"] = 0
        sensor["ambiguous_observation_count"] = 0
        sensor["observed_environment_entity_ids"] = []

    validated = validate_runtime.validate_events(
        events,
        tolerance_m=0.05,
        request=request,
        active_perception=False,
    )

    assert validated["position_error_m"] == pytest.approx(0.0)


def test_runtime_acceptance_derives_resting_pose_from_governed_geometry() -> None:
    assert expected_item_resting_position(acceptance_request()) == pytest.approx(
        (-0.3, 0.2, 0.08575)
    )


def test_acceptance_viewpoint_is_planned_from_staged_belief(tmp_path: Path) -> None:
    request = acceptance_request()
    stage_acceptance_world_inputs(tmp_path, request)
    request_path = tmp_path / "request.json"
    request_path.write_text(json.dumps(request), encoding="utf-8")
    scene = materialize_world_scene(request_path)
    sensors = sensor_configs(request, scene)

    assert len(sensors) == 2
    for sensor in sensors:
        plan = plan_active_viewpoint(scene, sensor)
        assert plan is not None
        assert plan.visible_target_entity_ids == (ENVIRONMENT_ID,)
        assert plan.report()["planning_source"] == "frozen_world_snapshot"


def test_runner_uses_governed_box_dimensions_and_normalizes_orientation() -> None:
    entity = {"geometry": {"kind": "box", "dimensions_m": [0.3, 0.2, 0.1]}}

    assert _box_dimensions(entity, label="fixture") == [0.3, 0.2, 0.1]
    assert _normalized_quaternion_xyzw([0.0, 0.0, 0.0, 0.5]) == [0.0, 0.0, 0.0, 1.0]


def test_runner_compensates_for_the_measured_grasp_transform() -> None:
    target, offset = _compensated_target_position(
        [-0.3, 0.2, 0.12],
        [0.35, 0.25, 0.5],
        [0.4, 0.2, 0.48],
    )

    assert offset == pytest.approx([-0.05, 0.05, 0.02])
    assert target == pytest.approx([-0.35, 0.25, 0.14])


def test_runner_rejects_missing_or_invalid_governed_geometry() -> None:
    with pytest.raises(ValueError, match="governed box geometry"):
        _box_dimensions({}, label="fixture")
    with pytest.raises(ValueError, match="finite and positive"):
        _box_dimensions(
            {"geometry": {"kind": "box", "dimensions_m": [0.3, 0.0, 0.1]}},
            label="fixture",
        )
    with pytest.raises(RuntimeError, match="invalid world orientation"):
        _normalized_quaternion_xyzw([0.0, 0.0, 0.0, 0.0])


def test_runtime_acceptance_rejects_a_false_controller_success() -> None:
    with pytest.raises(ValueError, match="expected target"):
        validate_events(_events(item_position=[0.4, 0.2, 0.12]), tolerance_m=0.05)


def test_runtime_acceptance_requires_isaac_six() -> None:
    with pytest.raises(ValueError, match="6.x"):
        validate_events(_events(version="5.1.0"), tolerance_m=0.05)


def test_runtime_acceptance_rejects_unattested_candidate_likelihoods() -> None:
    events = _events()
    ambiguous = next(
        event["observation"]
        for event in events
        if event.get("observation", {}).get("observation_kind") == "ambiguous"
    )
    ambiguous["identity_candidates"][0]["likelihood"] = 0.6

    with pytest.raises(ValueError, match="different from its governed model"):
        validate_events(events, tolerance_m=0.05)


def test_runtime_acceptance_preserves_failure_evidence_in_existing_empty_directory(
    tmp_path: Path,
    monkeypatch,
) -> None:
    def no_gpu() -> str:
        raise RuntimeError("GPU unavailable")

    output_dir = tmp_path / "acceptance"
    output_dir.mkdir()
    monkeypatch.setattr(validate_runtime, "_source_revision", lambda: "a" * 40)
    monkeypatch.setattr(validate_runtime, "_gpu_inventory", no_gpu)
    monkeypatch.setattr(
        sys,
        "argv",
        ["validate_runtime.py", "--output-dir", str(output_dir)],
    )

    with pytest.raises(RuntimeError, match="GPU unavailable"):
        validate_runtime.main()

    manifest = json.loads((output_dir / "acceptance.json").read_text(encoding="utf-8"))
    request = json.loads((output_dir / "request.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "failed"
    assert manifest["error"] == "GPU unavailable"
    assert manifest["request_sha256"]
    assert manifest["evaluator_world_sha256"]
    assert "evaluator" not in json.dumps(request)
    scene = materialize_world_scene(output_dir / "request.json")
    assert scene["schema"] == "lodge.external-world-scene.v1"
    assert len(scene["entities"]) == 8


def test_runtime_acceptance_rejects_a_dirty_source_checkout(monkeypatch) -> None:
    completed = type("Completed", (), {"stdout": " M runner.py\n"})()
    monkeypatch.setattr(validate_runtime.subprocess, "run", lambda *args, **kwargs: completed)

    with pytest.raises(RuntimeError, match="clean source checkout"):
        validate_runtime._source_revision()
