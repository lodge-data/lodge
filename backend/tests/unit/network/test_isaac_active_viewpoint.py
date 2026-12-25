from __future__ import annotations

import math

import pytest

from integrations.isaac_sim.active_viewpoint import plan_active_viewpoint
from integrations.isaac_sim.line_of_sight_sensor import sensor_config
from integrations.isaac_sim.observer_motion import ObserverMotion

OBSERVER_ID = "00000000-0000-4000-8000-000000000001"
TARGET_ID = "00000000-0000-4000-8000-000000000002"
OBSTACLE_ID = "00000000-0000-4000-8000-000000000003"


def _entity(entity_id: str, position: list[float], dimensions: list[float]) -> dict:
    return {
        "id": entity_id,
        "frame": {
            "position_m": position,
            "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
        },
        "geometry": {"kind": "box", "dimensions_m": dimensions},
    }


def _scene(*extra: dict) -> dict:
    return {
        "roles": {"observer": [OBSERVER_ID]},
        "entities": [
            _entity(OBSERVER_ID, [-1.0, 0.0, 0.5], [0.1, 0.1, 0.1]),
            _entity(TARGET_ID, [0.0, 0.0, 0.2], [0.1, 0.1, 0.1]),
            *extra,
        ],
    }


def _request(**active_overrides: object) -> dict:
    return {
        "parameters": {
            "line_of_sight_sensor": {
                "observer_role": "observer",
                "local_forward": [1.0, 0.0, 0.0],
                "field_of_view_degrees": 40.0,
                "max_range_m": 2.0,
                "active_viewpoint": {
                    "target_entity_ids": [TARGET_ID],
                    "candidate_count": 8,
                    "standoff_m": 0.8,
                    "height_offset_m": 0.2,
                    "clearance_m": 0.05,
                    "motion_frames": 30,
                    **active_overrides,
                },
            }
        }
    }


def _plan(request: dict | None = None, scene: dict | None = None):
    request = request or _request()
    scene = scene or _scene()
    sensor = sensor_config(request, scene)
    assert sensor is not None
    return plan_active_viewpoint(scene, sensor)


def test_selects_nearest_collision_free_view_from_frozen_belief() -> None:
    plan = _plan()

    assert plan is not None
    assert plan.candidate_index == 4
    assert plan.position_m == pytest.approx((-0.8, 0.0, 0.4))
    assert plan.visible_target_entity_ids == (TARGET_ID,)
    assert plan.motion_frames == 30
    assert len(plan.planning_input_sha256) == 64
    assert plan.report()["planning_source"] == "frozen_world_snapshot"


def test_known_obstacle_rejects_the_nearest_motion_path() -> None:
    obstacle = _entity(OBSTACLE_ID, [-0.75, 0.0, 0.4], [0.1, 0.1, 0.1])
    plan = _plan(scene=_scene(obstacle))

    assert plan is not None
    assert plan.candidate_index != 4


def test_planning_digest_changes_with_belief_not_external_truth() -> None:
    first = _plan()
    shifted = _scene()
    shifted["entities"][1]["frame"]["position_m"] = [0.1, 0.0, 0.2]
    second = _plan(scene=shifted)

    assert first is not None and second is not None
    assert first.planning_input_sha256 != second.planning_input_sha256


def test_viewpoint_search_is_optional() -> None:
    request = _request()
    del request["parameters"]["line_of_sight_sensor"]["active_viewpoint"]
    scene = _scene()
    sensor = sensor_config(request, scene)

    assert sensor is not None
    assert plan_active_viewpoint(scene, sensor) is None


@pytest.mark.parametrize(
    ("override", "message"),
    [
        ({"target_entity_ids": ["unknown"]}, "outside the frozen scene"),
        ({"target_entity_ids": [TARGET_ID, TARGET_ID]}, "must be unique"),
        ({"candidate_count": 65}, "candidate count"),
        ({"standoff_m": 3.0}, "standoff"),
        ({"motion_frames": 0}, "motion frames"),
        ({"mystery": True}, "unsupported fields"),
    ],
)
def test_rejects_unscoped_or_unbounded_configuration(
    override: dict[str, object], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        _plan(_request(**override))


def test_fails_when_known_geometry_blocks_every_candidate() -> None:
    obstacle = _entity(OBSTACLE_ID, [0.0, 0.0, 0.2], [5.0, 5.0, 5.0])

    with pytest.raises(ValueError, match="no collision-free view"):
        _plan(scene=_scene(obstacle))


def test_observer_motion_interpolates_and_normalizes_orientation() -> None:
    plan = _plan()
    assert plan is not None
    motion = ObserverMotion(
        entity_id=OBSERVER_ID,
        prim_path="/World/LodgeObservers/test",
        start_position_m=(-1.0, 0.0, 0.5),
        start_orientation_xyzw=(0.0, 0.0, 0.0, 1.0),
        plan=plan,
        translate_op=None,
        orient_op=None,
    )

    start = motion.pose_at(0)
    middle = motion.pose_at(15)
    end = motion.pose_at(30)

    assert start["position_m"] == pytest.approx([-1.0, 0.0, 0.5])
    assert middle["position_m"] == pytest.approx([-0.9, 0.0, 0.45])
    assert end["position_m"] == pytest.approx(plan.position_m)
    assert math.sqrt(
        sum(value * value for value in end["orientation_quaternion_xyzw"])
    ) == pytest.approx(1.0)
