from __future__ import annotations

import math

import pytest

from integrations.isaac_sim.planar_path_execution import PlanarPathExecution
from integrations.isaac_sim.planar_path_planner import (
    MAX_PLANAR_OBSTACLES,
    PlanarObstacle,
    PlanarPathError,
    body_bounds,
    obstacles_from_world_stage,
    plan_planar_path,
)


def _obstacle(
    *,
    entity_id: str = "obstacle",
    minimum_xy_m: tuple[float, float] = (0.8, -0.2),
    maximum_xy_m: tuple[float, float] = (1.2, 0.2),
    vertical_interval_m: tuple[float, float] = (0.0, 2.0),
) -> PlanarObstacle:
    return PlanarObstacle(
        entity_id=entity_id,
        canonical_name=entity_id,
        minimum_xy_m=minimum_xy_m,
        maximum_xy_m=maximum_xy_m,
        vertical_interval_m=vertical_interval_m,
        geometry_kind="box",
    )


def test_visibility_path_detours_around_relevant_frozen_geometry() -> None:
    path = plan_planar_path(
        start_xy_m=(0.0, 0.0),
        goal_xy_m=(2.0, 0.0),
        obstacles=[_obstacle()],
        clearance_m=0.3,
        body_vertical_interval_m=(0.1, 1.9),
    )

    assert len(path.waypoints_xy_m) == 4
    assert path.waypoints_xy_m[0] == (0.0, 0.0)
    assert path.waypoints_xy_m[-1] == (2.0, 0.0)
    assert {point[1] for point in path.waypoints_xy_m[1:-1]} in ({-0.5}, {0.5})
    payload = path.as_payload()
    assert payload["direct_path"] is False
    assert payload["obstacles"][0]["minimum_xy_m"] == pytest.approx([0.5, -0.5])
    assert payload["sha256"] == path.as_payload()["sha256"]


def test_vertical_filter_keeps_non_intersecting_geometry_out_of_the_plan() -> None:
    path = plan_planar_path(
        start_xy_m=(0.0, 0.0),
        goal_xy_m=(2.0, 0.0),
        obstacles=[_obstacle(vertical_interval_m=(2.1, 3.0))],
        clearance_m=0.3,
        body_vertical_interval_m=(0.1, 1.9),
    )

    assert path.waypoints_xy_m == ((0.0, 0.0), (2.0, 0.0))
    assert path.obstacles == ()


def test_planner_fails_closed_for_unsafe_endpoints_and_unbounded_worlds() -> None:
    with pytest.raises(PlanarPathError, match="start lies inside"):
        plan_planar_path(
            start_xy_m=(1.0, 0.0),
            goal_xy_m=(2.0, 0.0),
            obstacles=[_obstacle()],
            clearance_m=0.3,
            body_vertical_interval_m=(0.1, 1.9),
        )

    obstacles = [
        _obstacle(
            entity_id=f"obstacle-{index}",
            minimum_xy_m=(100.0 + index, 100.0),
            maximum_xy_m=(100.5 + index, 100.5),
        )
        for index in range(MAX_PLANAR_OBSTACLES + 1)
    ]
    with pytest.raises(PlanarPathError, match="maximum is"):
        plan_planar_path(
            start_xy_m=(0.0, 0.0),
            goal_xy_m=(2.0, 0.0),
            obstacles=obstacles,
            clearance_m=0.3,
            body_vertical_interval_m=(0.1, 1.9),
        )


def test_stage_bounds_are_projected_through_the_frozen_belief_frame() -> None:
    scene = {
        "entities": [
            {
                "id": "fixture",
                "canonical_name": "Rotated fixture",
                "frame": {
                    "position_m": [2.0, 3.0, 1.0],
                    "orientation_quaternion_xyzw": [
                        0.0,
                        0.0,
                        math.sin(math.pi / 4),
                        math.cos(math.pi / 4),
                    ],
                },
            }
        ]
    }
    world_stage = {
        "instantiated_entities": [
            {
                "entity_id": "fixture",
                "geometry_kind": "glb",
                "local_bounds_m": {
                    "minimum_m": [-1.0, -0.5, -0.25],
                    "maximum_m": [1.0, 0.5, 0.25],
                },
            }
        ]
    }

    obstacle = obstacles_from_world_stage(
        scene,
        world_stage,
        excluded_entity_ids=set(),
    )[0]

    assert obstacle.minimum_xy_m == pytest.approx((1.5, 2.0))
    assert obstacle.maximum_xy_m == pytest.approx((2.5, 4.0))
    assert obstacle.vertical_interval_m == pytest.approx((0.75, 1.25))
    assert obstacle.geometry_kind == "glb"


def test_hidden_physical_box_dimensions_do_not_enter_the_belief_plan() -> None:
    scene = {
        "entities": [
            {
                "id": "fixture",
                "canonical_name": "Believed fixture",
                "geometry": {"kind": "box", "dimensions_m": [1.0, 2.0, 1.0]},
                "frame": {
                    "position_m": [0.0, 0.0, 0.5],
                    "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                },
            }
        ]
    }
    physical_stage = {
        "instantiated_entities": [
            {
                "entity_id": "fixture",
                "geometry_kind": "box",
                "local_bounds_m": {
                    "minimum_m": [-50.0, -50.0, -50.0],
                    "maximum_m": [50.0, 50.0, 50.0],
                },
            }
        ]
    }

    obstacle = obstacles_from_world_stage(
        scene,
        physical_stage,
        excluded_entity_ids=set(),
    )[0]

    assert obstacle.minimum_xy_m == (-0.5, -1.0)
    assert obstacle.maximum_xy_m == (0.5, 1.0)
    assert obstacle.vertical_interval_m == (0.0, 1.0)


def test_stage_geometry_without_frozen_identity_fails_closed() -> None:
    with pytest.raises(PlanarPathError, match="no entity identity"):
        obstacles_from_world_stage(
            {"entities": []},
            {"instantiated_entities": [{"geometry_kind": "box"}]},
            excluded_entity_ids=set(),
        )


def test_mobile_body_bounds_come_from_ontology_geometry() -> None:
    clearance, vertical = body_bounds(
        {"geometry": {"kind": "box", "dimensions_m": [0.6, 0.8, 1.8]}},
        spawn_position_m=[0.0, 0.0, 1.0],
        additional_clearance_m=0.1,
    )

    assert clearance == pytest.approx(0.6)
    assert vertical == pytest.approx((0.1, 1.9))


def test_visual_mesh_body_bounds_come_from_frozen_physical_properties() -> None:
    clearance, vertical = body_bounds(
        {
            "geometry": {"kind": "glb", "visual_node_paths": [["H1"]]},
            "properties": {"physical_dimensions_m": [0.7, 0.4, 1.8]},
        },
        spawn_position_m=[0.0, 0.0, 1.05],
        additional_clearance_m=0.2,
    )

    assert clearance == pytest.approx(((0.7**2 + 0.4**2) ** 0.5) / 2 + 0.2)
    assert vertical == pytest.approx((0.15, 1.95))


def test_measured_stall_replans_and_retains_each_plan() -> None:
    obstacle = _obstacle()

    def planner(start_xy_m):
        return plan_planar_path(
            start_xy_m=start_xy_m,
            goal_xy_m=(2.0, 0.0),
            obstacles=[obstacle],
            clearance_m=0.3,
            body_vertical_interval_m=(0.1, 1.9),
        )

    execution = PlanarPathExecution(
        initial_path=planner((0.0, 0.0)),
        planner=planner,
        waypoint_tolerance_m=0.1,
        minimum_progress_m=0.01,
        stalled_observation_limit=2,
        maximum_replans=1,
    )

    assert execution.observe((0.0, 0.0))["replanned"] is False
    assert execution.observe((0.0, 0.0))["replanned"] is False
    assert execution.observe((0.0, 0.0))["replanned"] is True
    payload = execution.as_payload()
    assert payload["replan_count"] == 1
    assert [plan["reason"] for plan in payload["plans"]] == [
        "initial",
        "measured_progress_stalled",
    ]
    assert payload["sha256"] == execution.as_payload()["sha256"]


def test_measured_progress_advances_each_waypoint_to_the_real_goal() -> None:
    path = plan_planar_path(
        start_xy_m=(0.0, 0.0),
        goal_xy_m=(2.0, 0.0),
        obstacles=[_obstacle()],
        clearance_m=0.3,
        body_vertical_interval_m=(0.1, 1.9),
    )
    execution = PlanarPathExecution(
        initial_path=path,
        planner=lambda start: plan_planar_path(
            start_xy_m=start,
            goal_xy_m=(2.0, 0.0),
            obstacles=[_obstacle()],
            clearance_m=0.3,
            body_vertical_interval_m=(0.1, 1.9),
        ),
        waypoint_tolerance_m=0.01,
        minimum_progress_m=0.001,
        stalled_observation_limit=10,
        maximum_replans=1,
    )

    for waypoint in path.waypoints_xy_m[1:]:
        outcome = execution.observe(waypoint)

    assert outcome["reached_goal"] is True
    assert execution.reached_goal is True
    assert len(execution.as_payload()["transitions"]) == len(path.waypoints_xy_m) - 1
