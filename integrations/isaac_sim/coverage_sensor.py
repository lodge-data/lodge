"""Identity-independent bounded ray-grid coverage sensing."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Callable, Literal

MAX_COVERAGE_RAYS_PER_SAMPLE = 4_096


@dataclass(frozen=True)
class CoverageRayGridConfig:
    horizontal_ray_count: int
    vertical_field_of_view_degrees: float
    vertical_ray_count: int

    @property
    def ray_count(self) -> int:
        return self.horizontal_ray_count * self.vertical_ray_count


@dataclass(frozen=True)
class CoverageRay:
    origin_m: tuple[float, float, float]
    endpoint_m: tuple[float, float, float]
    terminal_kind: Literal["clear", "occupied"]


def parse_coverage_ray_grid(
    raw: object,
    *,
    horizontal_field_of_view_degrees: float,
) -> CoverageRayGridConfig | None:
    if raw is None:
        return None
    if not isinstance(raw, dict):
        raise ValueError("coverage ray grid configuration must be an object")
    unknown = set(raw) - {
        "horizontal_ray_count",
        "vertical_field_of_view_degrees",
        "vertical_ray_count",
    }
    if unknown:
        raise ValueError(f"coverage ray grid has unsupported fields: {sorted(unknown)}")
    if horizontal_field_of_view_degrees >= 180:
        raise ValueError("coverage ray grid requires a horizontal field of view below 180 degrees")
    config = CoverageRayGridConfig(
        horizontal_ray_count=_bounded_integer(
            raw.get("horizontal_ray_count", 61),
            label="coverage horizontal ray count",
            minimum=1,
            maximum=512,
        ),
        vertical_field_of_view_degrees=_bounded_nonnegative_float(
            raw.get("vertical_field_of_view_degrees", 0.0),
            label="coverage vertical field of view",
            minimum=0.0,
            maximum=179.0,
        ),
        vertical_ray_count=_bounded_integer(
            raw.get("vertical_ray_count", 1),
            label="coverage vertical ray count",
            minimum=1,
            maximum=512,
        ),
    )
    if config.ray_count > MAX_COVERAGE_RAYS_PER_SAMPLE:
        raise ValueError(
            f"coverage ray grid cannot exceed {MAX_COVERAGE_RAYS_PER_SAMPLE} rays per sample"
        )
    return config


def coverage_rays(
    *,
    origin_m: tuple[float, float, float],
    orientation_quaternion_xyzw: tuple[float, float, float, float],
    local_forward: tuple[float, float, float],
    horizontal_field_of_view_degrees: float,
    max_range_m: float,
    grid: CoverageRayGridConfig,
    raycast_closest: Callable[
        [tuple[float, float, float], tuple[float, float, float], float], object
    ],
) -> list[CoverageRay]:
    """Measure rays against physical geometry without prior entity identities."""

    reference_up = (0.0, 0.0, 1.0)
    if abs(_dot(local_forward, reference_up)) > 0.99:
        reference_up = (0.0, 1.0, 0.0)
    local_right = _unit(_cross(local_forward, reference_up), label="coverage right axis")
    local_up = _unit(_cross(local_right, local_forward), label="coverage up axis")
    forward = _unit(
        _rotate(local_forward, orientation_quaternion_xyzw),
        label="coverage forward axis",
    )
    right = _unit(
        _rotate(local_right, orientation_quaternion_xyzw),
        label="coverage right axis",
    )
    up = _unit(
        _rotate(local_up, orientation_quaternion_xyzw),
        label="coverage up axis",
    )
    rays: list[CoverageRay] = []
    for vertical_angle in _sample_angles(
        grid.vertical_ray_count,
        grid.vertical_field_of_view_degrees,
    ):
        for horizontal_angle in _sample_angles(
            grid.horizontal_ray_count,
            horizontal_field_of_view_degrees,
        ):
            direction = _unit(
                tuple(
                    forward[index]
                    + math.tan(math.radians(horizontal_angle)) * right[index]
                    + math.tan(math.radians(vertical_angle)) * up[index]
                    for index in range(3)
                ),
                label="coverage ray direction",
            )
            hit = raycast_closest(origin_m, direction, max_range_m)
            rays.append(
                CoverageRay(
                    origin_m=origin_m,
                    endpoint_m=_coverage_endpoint(
                        hit,
                        origin=origin_m,
                        direction=direction,
                        max_range_m=max_range_m,
                    ),
                    terminal_kind=(
                        "occupied"
                        if isinstance(hit, dict) and hit.get("hit") is True
                        else "clear"
                    ),
                )
            )
    return rays


def _sample_angles(count: int, field_of_view_degrees: float) -> tuple[float, ...]:
    if count == 1:
        return (0.0,)
    start = -field_of_view_degrees / 2.0
    step = field_of_view_degrees / (count - 1)
    return tuple(start + step * index for index in range(count))


def _coverage_endpoint(
    hit: object,
    *,
    origin: tuple[float, float, float],
    direction: tuple[float, float, float],
    max_range_m: float,
) -> tuple[float, float, float]:
    distance = max_range_m
    if isinstance(hit, dict) and hit.get("hit") is True:
        position = hit.get("position")
        if isinstance(position, (list, tuple)) and len(position) == 3:
            endpoint = tuple(float(value) for value in position)
            measured_distance = math.dist(origin, endpoint)
            if not all(math.isfinite(value) for value in endpoint) or not (
                0 < measured_distance <= max_range_m
            ):
                raise RuntimeError("PhysX coverage hit position is outside the sensor range")
            measured_direction = tuple(
                (endpoint[index] - origin[index]) / measured_distance for index in range(3)
            )
            if _dot(measured_direction, direction) >= 1.0 - 1e-6:
                return endpoint
            raise RuntimeError("PhysX coverage hit position is outside the cast ray")
        try:
            distance = float(hit.get("distance"))
        except (TypeError, ValueError) as exc:
            raise RuntimeError("PhysX coverage hit has no finite position or distance") from exc
        if not math.isfinite(distance) or not 0 < distance <= max_range_m:
            raise RuntimeError("PhysX coverage hit distance is outside the sensor range")
    return tuple(origin[index] + direction[index] * distance for index in range(3))


def _bounded_nonnegative_float(
    value: object,
    *,
    label: str,
    minimum: float,
    maximum: float,
) -> float:
    number = float(value)
    if not math.isfinite(number) or not minimum <= number <= maximum:
        raise ValueError(f"{label} must be between {minimum:g} and {maximum:g}")
    return number


def _bounded_integer(value: object, *, label: str, minimum: int, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{label} must be between {minimum} and {maximum}")
    return value


def _rotate(
    vector: tuple[float, float, float],
    quaternion_xyzw: tuple[float, float, float, float],
) -> tuple[float, float, float]:
    x, y, z, w = quaternion_xyzw
    norm = math.sqrt(x * x + y * y + z * z + w * w)
    if not math.isfinite(norm) or norm <= 1e-9:
        raise ValueError("coverage sensor orientation is invalid")
    x, y, z, w = x / norm, y / norm, z / norm, w / norm
    q = (x, y, z)
    cross_one = _cross(q, vector)
    cross_two = _cross(q, cross_one)
    return tuple(
        vector[index] + 2.0 * (w * cross_one[index] + cross_two[index])
        for index in range(3)
    )


def _unit(value: tuple[float, float, float], *, label: str) -> tuple[float, float, float]:
    length = math.sqrt(sum(component * component for component in value))
    if not math.isfinite(length) or length <= 1e-9:
        raise ValueError(f"{label} cannot be zero")
    return tuple(component / length for component in value)


def _cross(
    left: tuple[float, float, float],
    right: tuple[float, float, float],
) -> tuple[float, float, float]:
    return (
        left[1] * right[2] - left[2] * right[1],
        left[2] * right[0] - left[0] * right[2],
        left[0] * right[1] - left[1] * right[0],
    )


def _dot(left: tuple[float, float, float], right: tuple[float, float, float]) -> float:
    return sum(left[index] * right[index] for index in range(3))


__all__ = [
    "CoverageRay",
    "CoverageRayGridConfig",
    "MAX_COVERAGE_RAYS_PER_SAMPLE",
    "coverage_rays",
    "parse_coverage_ray_grid",
]
