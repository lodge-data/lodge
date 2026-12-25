from __future__ import annotations

import pytest

from integrations.isaac_sim import line_of_sight_sensor
from integrations.isaac_sim.line_of_sight_sensor import (
    sensor_config,
    sensor_configs,
    visible_entity_prim_paths,
)


def _scene() -> dict:
    return {
        "roles": {"observer": ["00000000-0000-4000-8000-000000000001"]},
        "entities": [
            {
                "id": "00000000-0000-4000-8000-000000000001",
                "frame": {
                    "position_m": [0.0, 0.0, 0.0],
                    "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                },
            }
        ],
    }


def _request(**overrides: object) -> dict:
    return {
        "parameters": {
            "line_of_sight_sensor": {
                "observer_role": "observer",
                "local_forward": [1.0, 0.0, 0.0],
                "field_of_view_degrees": 90.0,
                "max_range_m": 2.0,
                "sample_interval_frames": 15,
                "confidence": 0.8,
                **overrides,
            }
        }
    }


def test_sensor_configuration_is_bound_to_one_scene_role() -> None:
    config = sensor_config(_request(), _scene())

    assert config is not None
    assert config.observer_entity_id == "00000000-0000-4000-8000-000000000001"
    assert config.local_forward == pytest.approx((1.0, 0.0, 0.0))
    assert config.max_range_m == 2.0
    assert config.sample_interval_frames == 15
    assert config.confidence == 0.8
    assert config.measurement_model.report()["kind"] == "none"
    assert config.identity_model.report() == {"kind": "none", "candidate_sets": []}


def test_sensor_configuration_carries_an_explicit_measurement_model() -> None:
    config = sensor_config(
        _request(
            measurement_model={
                "seed": 17,
                "dropout_probability": 0.25,
                "position_noise_max_m": 0.02,
            }
        ),
        _scene(),
    )

    assert config is not None
    assert config.measurement_model.report() == {
        "kind": "deterministic_bounded_uniform_v1",
        "seed": 17,
        "dropout_probability": 0.25,
        "position_noise_max_m": 0.02,
    }


def test_sensor_configuration_carries_a_bounded_coverage_ray_grid() -> None:
    config = sensor_config(
        _request(
            coverage_ray_grid={
                "horizontal_ray_count": 45,
                "vertical_field_of_view_degrees": 30.0,
                "vertical_ray_count": 9,
            }
        ),
        _scene(),
    )

    assert config is not None
    assert config.coverage_ray_grid is not None
    assert config.coverage_ray_grid.ray_count == 405


def test_sensor_fleet_resolves_distinct_observer_entities() -> None:
    scene = _scene()
    second_id = "00000000-0000-4000-8000-000000000002"
    scene["roles"]["secondary"] = [second_id]
    scene["entities"].append(
        {
            "id": second_id,
            "frame": {
                "position_m": [0.0, 1.0, 0.0],
                "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
            },
        }
    )
    request = _request()
    first = request["parameters"]["line_of_sight_sensor"]
    request["parameters"]["line_of_sight_sensor"] = [
        first,
        {**first, "observer_role": "secondary", "sample_interval_frames": 20},
    ]

    configs = sensor_configs(request, scene)

    assert [config.observer_entity_id for config in configs] == [
        "00000000-0000-4000-8000-000000000001",
        second_id,
    ]
    assert [config.sample_interval_frames for config in configs] == [15, 20]


def test_sensor_fleet_indexes_one_multi_entity_observer_role() -> None:
    scene = _scene()
    second_id = "00000000-0000-4000-8000-000000000002"
    scene["roles"]["observer"].append(second_id)
    scene["entities"].append(
        {
            "id": second_id,
            "frame": {
                "position_m": [0.0, 1.0, 0.0],
                "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
            },
        }
    )
    request = _request(observer_index=0)
    first = request["parameters"]["line_of_sight_sensor"]
    request["parameters"]["line_of_sight_sensor"] = [
        first,
        {**first, "observer_index": 1, "sample_interval_frames": 20},
    ]

    configs = sensor_configs(request, scene)

    assert [config.observer_entity_id for config in configs] == [
        "00000000-0000-4000-8000-000000000001",
        second_id,
    ]


def test_sensor_configuration_rejects_an_unassigned_observer_index() -> None:
    with pytest.raises(ValueError, match="observer index"):
        sensor_config(_request(observer_index=1), _scene())


def test_sensor_fleet_rejects_duplicate_observer_identity() -> None:
    request = _request()
    sensor = request["parameters"]["line_of_sight_sensor"]
    request["parameters"]["line_of_sight_sensor"] = [sensor, dict(sensor)]

    with pytest.raises(ValueError, match="identities must be unique"):
        sensor_configs(request, _scene())


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"local_forward": [0.0, 0.0, 0.0]}, "cannot be zero"),
        ({"field_of_view_degrees": 181.0}, "field of view"),
        ({"max_range_m": 0.0}, "maximum range"),
        ({"sample_interval_frames": 0}, "sample interval"),
        ({"confidence": 1.1}, "confidence"),
    ],
)
def test_sensor_configuration_rejects_unphysical_values(
    override: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        sensor_config(_request(**override), _scene())


def test_sensor_emits_only_when_the_target_collider_is_the_first_hit(monkeypatch) -> None:
    target_path = "/World/LodgeWorld/Entities/target"
    monkeypatch.setattr(
        line_of_sight_sensor,
        "_world_position",
        lambda _stage, _path: (1.0, 0.0, 0.0),
    )
    config = sensor_config(_request(), _scene())
    assert config is not None
    world_stage = {"instantiated_entities": [{"entity_id": "target", "prim_path": target_path}]}

    visible = visible_entity_prim_paths(
        object(),
        scene=_scene(),
        world_stage=world_stage,
        config=config,
        raycast_closest=lambda _origin, _direction, _distance: {
            "hit": True,
            "collision": f"{target_path}/Mesh",
        },
    )
    diagnostics: dict[str, object] = {}
    occluded = visible_entity_prim_paths(
        object(),
        scene=_scene(),
        world_stage=world_stage,
        config=config,
        raycast_closest=lambda _origin, _direction, _distance: {
            "hit": True,
            "collision": "/World/Occluder",
        },
        diagnostics=diagnostics,
    )

    assert visible == [("target", target_path)]
    assert occluded == []
    assert diagnostics == {
        "outcome_counts": {"occluded": 1},
        "last_probe_by_entity": {
            "target": {
                "outcome": "occluded",
                "distance_m": 1.0,
                "origin_m": [0.0, 0.0, 0.0],
                "target_m": [1.0, 0.0, 0.0],
                "angle_degrees": 0.0,
                "hit_prim_path": "/World/Occluder",
            }
        },
    }


@pytest.mark.parametrize("position", [(3.0, 0.0, 0.0), (0.0, 1.0, 0.0)])
def test_sensor_does_not_raycast_outside_range_or_field_of_view(
    monkeypatch, position: tuple[float, float, float]
) -> None:
    calls = 0

    def raycast(_origin, _direction, _distance):
        nonlocal calls
        calls += 1
        return {"hit": True, "collision": "/World/LodgeWorld/Entities/target"}

    monkeypatch.setattr(
        line_of_sight_sensor,
        "_world_position",
        lambda _stage, _path: position,
    )
    config = sensor_config(_request(), _scene())
    assert config is not None

    assert (
        visible_entity_prim_paths(
            object(),
            scene=_scene(),
            world_stage={
                "instantiated_entities": [
                    {
                        "entity_id": "target",
                        "prim_path": "/World/LodgeWorld/Entities/target",
                    }
                ]
            },
            config=config,
            raycast_closest=raycast,
        )
        == []
    )
    assert calls == 0


def test_sensor_rotates_local_forward_from_the_observer_frame(monkeypatch) -> None:
    scene = _scene()
    scene["entities"][0]["frame"]["orientation_quaternion_xyzw"] = [
        0.0,
        0.0,
        2**-0.5,
        2**-0.5,
    ]
    monkeypatch.setattr(
        line_of_sight_sensor,
        "_world_position",
        lambda _stage, _path: (0.0, 1.0, 0.0),
    )
    config = sensor_config(_request(), scene)
    assert config is not None

    assert visible_entity_prim_paths(
        object(),
        scene=scene,
        world_stage={
            "instantiated_entities": [
                {"entity_id": "target", "prim_path": "/World/LodgeWorld/Entities/target"}
            ]
        },
        config=config,
        raycast_closest=lambda _origin, _direction, _distance: {
            "hit": True,
            "collision": "/World/LodgeWorld/Entities/target",
        },
    ) == [("target", "/World/LodgeWorld/Entities/target")]


def test_sensor_uses_executed_observer_frame_when_provided(monkeypatch) -> None:
    monkeypatch.setattr(
        line_of_sight_sensor,
        "_world_position",
        lambda _stage, _path: (0.0, 1.0, 0.0),
    )
    config = sensor_config(_request(), _scene())
    assert config is not None

    assert visible_entity_prim_paths(
        object(),
        scene=_scene(),
        world_stage={
            "instantiated_entities": [
                {"entity_id": "target", "prim_path": "/World/LodgeWorld/Entities/target"}
            ]
        },
        config=config,
        observer_frame={
            "position_m": [0.0, 0.0, 0.0],
            "orientation_quaternion_xyzw": [0.0, 0.0, 2**-0.5, 2**-0.5],
        },
        raycast_closest=lambda _origin, _direction, _distance: {
            "hit": True,
            "collision": "/World/LodgeWorld/Entities/target",
        },
    ) == [("target", "/World/LodgeWorld/Entities/target")]
