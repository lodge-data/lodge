from __future__ import annotations

import pytest

from integrations.isaac_sim.coverage_sensor import (
    CoverageRay,
    coverage_rays,
    parse_coverage_ray_grid,
)


def test_coverage_ray_grid_measures_clear_and_occupied_space_without_identities() -> None:
    grid = parse_coverage_ray_grid(
        {
            "horizontal_ray_count": 3,
            "vertical_field_of_view_degrees": 0.0,
            "vertical_ray_count": 1,
        },
        horizontal_field_of_view_degrees=90.0,
    )
    assert grid is not None

    def raycast(_origin, direction, _distance):
        if abs(direction[1]) < 0.01:
            return {"hit": False}
        return {"hit": True, "distance": 1.0}

    rays = coverage_rays(
        origin_m=(0.0, 0.0, 0.5),
        orientation_quaternion_xyzw=(0.0, 0.0, 0.0, 1.0),
        local_forward=(1.0, 0.0, 0.0),
        horizontal_field_of_view_degrees=90.0,
        max_range_m=2.0,
        grid=grid,
        raycast_closest=raycast,
    )

    assert [ray.terminal_kind for ray in rays] == ["occupied", "clear", "occupied"]
    assert rays[1].origin_m == (0.0, 0.0, 0.5)
    assert rays[1].endpoint_m == pytest.approx((2.0, 0.0, 0.5))
    assert rays[0].endpoint_m[0] == pytest.approx(2**-0.5)
    assert rays[0].endpoint_m[1] == pytest.approx(2**-0.5)
    assert rays[2].endpoint_m[1] == pytest.approx(-(2**-0.5))


def test_coverage_ray_prefers_the_physx_hit_position() -> None:
    grid = parse_coverage_ray_grid(
        {"horizontal_ray_count": 1},
        horizontal_field_of_view_degrees=60.0,
    )
    assert grid is not None

    rays = coverage_rays(
        origin_m=(1.0, 2.0, 3.0),
        orientation_quaternion_xyzw=(0.0, 0.0, 0.0, 1.0),
        local_forward=(1.0, 0.0, 0.0),
        horizontal_field_of_view_degrees=60.0,
        max_range_m=5.0,
        grid=grid,
        raycast_closest=lambda *_args: {
            "hit": True,
            "position": [2.25, 2.0, 3.0],
        },
    )

    assert rays == [
        CoverageRay(
            origin_m=(1.0, 2.0, 3.0),
            endpoint_m=(2.25, 2.0, 3.0),
            terminal_kind="occupied",
        )
    ]


@pytest.mark.parametrize(
    ("raw", "horizontal_fov", "message"),
    [
        ({"unexpected": 1}, 90.0, "unsupported fields"),
        ({"horizontal_ray_count": 0}, 90.0, "horizontal ray count"),
        ({"horizontal_ray_count": 512, "vertical_ray_count": 9}, 90.0, "4096"),
        ({"vertical_field_of_view_degrees": 180}, 90.0, "vertical field of view"),
        ({"horizontal_ray_count": 1}, 180.0, "below 180"),
    ],
)
def test_coverage_ray_grid_rejects_unbounded_or_ambiguous_configuration(
    raw: dict[str, object],
    horizontal_fov: float,
    message: str,
) -> None:
    with pytest.raises(ValueError, match=message):
        parse_coverage_ray_grid(
            raw,
            horizontal_field_of_view_degrees=horizontal_fov,
        )


def test_coverage_ray_rejects_malformed_physx_hits() -> None:
    grid = parse_coverage_ray_grid(
        {"horizontal_ray_count": 1},
        horizontal_field_of_view_degrees=60.0,
    )
    assert grid is not None

    with pytest.raises(RuntimeError, match="no finite position or distance"):
        coverage_rays(
            origin_m=(0.0, 0.0, 0.0),
            orientation_quaternion_xyzw=(0.0, 0.0, 0.0, 1.0),
            local_forward=(1.0, 0.0, 0.0),
            horizontal_field_of_view_degrees=60.0,
            max_range_m=5.0,
            grid=grid,
            raycast_closest=lambda *_args: {"hit": True},
        )


@pytest.mark.parametrize("position", [(0.0, 0.0, 0.0), (11.0, 0.0, 0.0)])
def test_coverage_ray_rejects_hit_positions_outside_the_ray(
    position: tuple[float, float, float],
) -> None:
    grid = parse_coverage_ray_grid(
        {"horizontal_ray_count": 1},
        horizontal_field_of_view_degrees=60.0,
    )
    assert grid is not None

    with pytest.raises(RuntimeError, match="position is outside"):
        coverage_rays(
            origin_m=(0.0, 0.0, 0.0),
            orientation_quaternion_xyzw=(0.0, 0.0, 0.0, 1.0),
            local_forward=(1.0, 0.0, 0.0),
            horizontal_field_of_view_degrees=60.0,
            max_range_m=10.0,
            grid=grid,
            raycast_closest=lambda *_args: {"hit": True, "position": position},
        )


def test_coverage_ray_rejects_an_off_axis_hit_position() -> None:
    grid = parse_coverage_ray_grid(
        {"horizontal_ray_count": 1},
        horizontal_field_of_view_degrees=60.0,
    )
    assert grid is not None

    with pytest.raises(RuntimeError, match="outside the cast ray"):
        coverage_rays(
            origin_m=(0.0, 0.0, 0.0),
            orientation_quaternion_xyzw=(0.0, 0.0, 0.0, 1.0),
            local_forward=(1.0, 0.0, 0.0),
            horizontal_field_of_view_degrees=60.0,
            max_range_m=10.0,
            grid=grid,
            raycast_closest=lambda *_args: {
                "hit": True,
                "position": (1.0, 1.0, 0.0),
            },
        )
