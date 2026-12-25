from __future__ import annotations

import pytest

from integrations.isaac_sim import observer_runtime
from integrations.isaac_sim.coverage_sensor import CoverageRay
from integrations.isaac_sim.observer_runtime import ObserverFleetRuntime
from integrations.isaac_sim.sensor_measurement import MeasurementDecision

FIRST_ID = "00000000-0000-4000-8000-000000000001"
SECOND_ID = "00000000-0000-4000-8000-000000000002"


def _scene() -> dict:
    return {
        "roles": {"first": [FIRST_ID], "second": [SECOND_ID]},
        "entities": [
            _observer(FIRST_ID, [0.0, 0.0, 0.0]),
            _observer(SECOND_ID, [0.0, 1.0, 0.0]),
        ],
    }


def _observer(entity_id: str, position: list[float]) -> dict:
    return {
        "id": entity_id,
        "frame": {
            "position_m": position,
            "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
        },
    }


def _request(first_interval: int = 2, second_interval: int = 3) -> dict:
    return {
        "parameters": {
            "line_of_sight_sensor": [
                _sensor("first", first_interval, 0.9),
                _sensor("second", second_interval, 0.8),
            ]
        }
    }


def _sensor(role: str, interval: int, confidence: float) -> dict:
    return {
        "observer_role": role,
        "sample_interval_frames": interval,
        "confidence": confidence,
    }


def test_observer_fleet_keeps_sampling_and_evidence_independent(monkeypatch) -> None:
    monkeypatch.setattr(
        observer_runtime,
        "visible_entity_prim_paths",
        lambda _stage, **_kwargs: [("target", "/World/target")],
    )
    fleet = ObserverFleetRuntime.prepare(_request(), _scene())
    emitted: list[tuple[str, str, str, float]] = []
    arguments = {
        "stage": object(),
        "scene": _scene(),
        "world_stage": {
            "instantiated_entities": [
                {"entity_id": "target", "prim_path": "/World/target"}
            ]
        },
        "raycast_closest": lambda *_args: {},
        "emit_environment": lambda *values: emitted.append(values),
    }

    for frame in (2, 3, 6):
        fleet.sample(frame, **arguments)

    assert [row[2] for row in emitted] == [FIRST_ID, SECOND_ID, FIRST_ID, SECOND_ID]
    assert [row[3] for row in emitted] == [0.9, 0.8, 0.9, 0.8]
    report = fleet.report()
    assert [row["sample_count"] for row in report] == [2, 2]
    assert [row["target_check_count"] for row in report] == [2, 2]
    assert [row["measurement_candidate_count"] for row in report] == [2, 2]
    assert [row["emitted_observation_count"] for row in report] == [2, 2]
    assert [row["dropped_observation_count"] for row in report] == [0, 0]
    assert all(len(row["dropped_measurements_sha256"]) == 64 for row in report)


def test_observer_fleet_enforces_one_aggregate_target_check_budget(monkeypatch) -> None:
    monkeypatch.setattr(observer_runtime, "MAX_TARGET_CHECKS_PER_TASK", 1)
    monkeypatch.setattr(observer_runtime, "visible_entity_prim_paths", lambda *_args, **_kwargs: [])
    fleet = ObserverFleetRuntime.prepare(_request(1, 1), _scene())

    with pytest.raises(RuntimeError, match="target-check budget"):
        fleet.sample(
            1,
            stage=object(),
            scene=_scene(),
            world_stage={
                "instantiated_entities": [
                    {"entity_id": "target", "prim_path": "/World/target"}
                ]
            },
            raycast_closest=lambda *_args: {},
            emit_environment=lambda *_args: None,
        )


def test_observer_fleet_emits_identity_independent_coverage_rays(monkeypatch) -> None:
    request = _request()
    request["parameters"]["line_of_sight_sensor"][0]["coverage_ray_grid"] = {
        "horizontal_ray_count": 2
    }
    monkeypatch.setattr(observer_runtime, "visible_entity_prim_paths", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(
        observer_runtime,
        "sensor_world_pose",
        lambda **_kwargs: ((0.0, 0.0, 0.5), (0.0, 0.0, 0.0, 1.0)),
    )
    monkeypatch.setattr(
        observer_runtime,
        "coverage_rays",
        lambda **_kwargs: [
            CoverageRay((0.0, 0.0, 0.5), (1.0, 0.0, 0.5), "occupied"),
            CoverageRay((0.0, 0.0, 0.5), (0.0, 2.0, 0.5), "clear"),
        ],
    )
    fleet = ObserverFleetRuntime.prepare(request, _scene())
    emitted: list[tuple[str, CoverageRay, float]] = []

    fleet.sample(
        2,
        stage=object(),
        scene=_scene(),
        world_stage={"instantiated_entities": []},
        raycast_closest=lambda *_args: {},
        emit_environment=lambda *_args: None,
        emit_coverage=lambda *values: emitted.append(values),
    )

    assert [row[0] for row in emitted] == [FIRST_ID, FIRST_ID]
    assert [row[1].terminal_kind for row in emitted] == ["occupied", "clear"]
    assert [row[2] for row in emitted] == [0.9, 0.9]
    report = fleet.report()[0]
    assert report["emitted_coverage_ray_count"] == 2
    assert report["coverage_ray_grid"] == {
        "horizontal_ray_count": 2,
        "vertical_field_of_view_degrees": 0.0,
        "vertical_ray_count": 1,
    }


def test_observer_fleet_rejects_a_coverage_plan_above_the_task_limit() -> None:
    request = _request(first_interval=1)
    request["parameters"]["line_of_sight_sensor"][0]["coverage_ray_grid"] = {
        "horizontal_ray_count": 512,
        "vertical_ray_count": 8,
    }
    fleet = ObserverFleetRuntime.prepare(request, _scene())

    with pytest.raises(ValueError, match="10000 rays"):
        fleet.validate_frame_budget(3)


def test_ambiguous_measurement_decisions_do_not_key_on_hidden_identity(monkeypatch) -> None:
    scene = _scene()
    scene["entities"].extend([{"id": "target"}, {"id": "lookalike"}])
    request = _request()
    request["parameters"]["line_of_sight_sensor"][0]["identity_model"] = {
        "candidate_sets": [
            {
                "detection_id": "public-track",
                "candidates": [
                    {"entity_id": "target", "likelihood": 0.6},
                    {"entity_id": "lookalike", "likelihood": 0.4},
                ],
            }
        ]
    }
    monkeypatch.setattr(
        observer_runtime,
        "visible_entity_prim_paths",
        lambda _stage, **_kwargs: [("target", "/World/target")],
    )
    measurement_keys: list[str] = []

    def decide(_config, **kwargs):
        measurement_keys.append(kwargs["entity_id"])
        return MeasurementDecision(False, (0.0, 0.0, 0.0))

    monkeypatch.setattr(observer_runtime, "measurement_decision", decide)
    emitted: list[tuple] = []
    fleet = ObserverFleetRuntime.prepare(request, scene)

    fleet.sample(
        2,
        stage=object(),
        scene=scene,
        world_stage={"instantiated_entities": [{"entity_id": "target"}]},
        raycast_closest=lambda *_args: {},
        emit_environment=lambda *values: emitted.append(values),
    )

    assert measurement_keys == ["detection:public-track"]
    assert emitted[0][-1].detection_id == "public-track"
    report = fleet.report()[0]
    assert report["observed_environment_entity_ids"] == []
    assert report["ambiguous_observation_count"] == 1
