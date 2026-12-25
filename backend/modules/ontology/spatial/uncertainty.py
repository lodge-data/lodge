"""Validated SE(3) uncertainty and conservative frame-path propagation."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass
from typing import Any

UNCERTAINTY_SCHEMA = "lodge.spatial-transform-uncertainty.v1"
GAUSSIAN_SE3 = "gaussian_se3"
BOUNDED_SE3 = "bounded_se3"
PERTURBATION_MODEL = "left_se3"
VECTOR_SIZE = 6
MATRIX_SIZE = VECTOR_SIZE * VECTOR_SIZE


@dataclass(frozen=True)
class PropagatedSpatialUncertainty:
    distribution: str
    parameters: tuple[float, ...]
    method: str
    contributing_transform_ids: tuple[uuid.UUID, ...]


def normalize_transform_uncertainty(value: dict[str, Any] | None) -> dict[str, Any] | None:
    """Return one canonical, finite uncertainty payload or fail closed."""

    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError("spatial transform uncertainty must be an object")
    if value.get("schema") != UNCERTAINTY_SCHEMA:
        raise ValueError(f"spatial transform uncertainty schema must be {UNCERTAINTY_SCHEMA}")
    if value.get("perturbation") != PERTURBATION_MODEL:
        raise ValueError("spatial transform uncertainty must use left_se3 perturbations")
    distribution = value.get("distribution")
    if distribution == GAUSSIAN_SE3:
        _reject_unknown_fields(value, {"schema", "distribution", "perturbation", "covariance"})
        covariance = _finite_vector(value.get("covariance"), MATRIX_SIZE, "covariance")
        _validate_covariance(covariance)
        return {
            "schema": UNCERTAINTY_SCHEMA,
            "distribution": GAUSSIAN_SE3,
            "perturbation": PERTURBATION_MODEL,
            "covariance": list(covariance),
        }
    if distribution == BOUNDED_SE3:
        _reject_unknown_fields(value, {"schema", "distribution", "perturbation", "half_widths"})
        half_widths = _finite_vector(value.get("half_widths"), VECTOR_SIZE, "half_widths")
        if any(number < 0 for number in half_widths):
            raise ValueError("spatial uncertainty half-widths cannot be negative")
        if any(number > 1_000_000 for number in half_widths[:3]) or any(
            number > math.pi for number in half_widths[3:]
        ):
            raise ValueError("spatial uncertainty half-widths exceed supported metric bounds")
        return {
            "schema": UNCERTAINTY_SCHEMA,
            "distribution": BOUNDED_SE3,
            "perturbation": PERTURBATION_MODEL,
            "half_widths": list(half_widths),
        }
    raise ValueError("spatial uncertainty distribution must be gaussian_se3 or bounded_se3")


def transform_uncertainty(
    transform_id: uuid.UUID,
    value: dict[str, Any] | None,
) -> PropagatedSpatialUncertainty | None:
    normalized = normalize_transform_uncertainty(value)
    if normalized is None:
        return None
    distribution = str(normalized["distribution"])
    parameter_key = "covariance" if distribution == GAUSSIAN_SE3 else "half_widths"
    return PropagatedSpatialUncertainty(
        distribution=distribution,
        parameters=tuple(normalized[parameter_key]),
        method="source_distribution",
        contributing_transform_ids=(transform_id,),
    )


def compose_uncertainty(
    parent: PropagatedSpatialUncertainty,
    child: PropagatedSpatialUncertainty,
    *,
    parent_position: tuple[float, float, float],
    parent_quaternion: tuple[float, float, float, float],
) -> PropagatedSpatialUncertainty | None:
    """First-order independent composition; mixed families remain unknown."""

    if parent.distribution != child.distribution:
        return None
    adjoint = _adjoint(parent_position, parent_quaternion)
    if parent.distribution == GAUSSIAN_SE3:
        parent_covariance = _matrix(parent.parameters)
        child_covariance = _matrix(child.parameters)
        transported = _multiply(_multiply(adjoint, child_covariance), _transpose(adjoint))
        parameters = tuple(
            parent_covariance[row][column] + transported[row][column]
            for row in range(VECTOR_SIZE)
            for column in range(VECTOR_SIZE)
        )
        method = "first_order_independent_gaussian_se3"
    else:
        transported_bounds = [
            sum(
                abs(adjoint[row][column]) * child.parameters[column]
                for column in range(VECTOR_SIZE)
            )
            for row in range(VECTOR_SIZE)
        ]
        parameters = tuple(
            parent.parameters[index] + transported_bounds[index]
            for index in range(VECTOR_SIZE)
        )
        method = "first_order_conservative_bounded_se3"
    return PropagatedSpatialUncertainty(
        distribution=parent.distribution,
        parameters=parameters,
        method=method,
        contributing_transform_ids=(
            *parent.contributing_transform_ids,
            *child.contributing_transform_ids,
        ),
    )


def serialize_uncertainty(
    uncertainty: PropagatedSpatialUncertainty | None,
    *,
    missing_transform_ids: tuple[uuid.UUID, ...] = (),
    incompatible: bool = False,
) -> dict[str, Any]:
    if uncertainty is None:
        return {
            "status": "unknown",
            "reason": (
                "incompatible_distributions" if incompatible else "missing_source_uncertainty"
            ),
            "missing_transform_ids": [str(value) for value in missing_transform_ids],
        }
    payload: dict[str, Any] = {
        "status": "quantified",
        "schema": UNCERTAINTY_SCHEMA,
        "distribution": uncertainty.distribution,
        "perturbation": PERTURBATION_MODEL,
        "propagation_method": uncertainty.method,
        "contributing_transform_ids": [
            str(value) for value in uncertainty.contributing_transform_ids
        ],
    }
    if uncertainty.distribution == GAUSSIAN_SE3:
        payload["covariance"] = list(uncertainty.parameters)
        payload["translation_sigma_m"] = [
            math.sqrt(max(0.0, uncertainty.parameters[index * VECTOR_SIZE + index]))
            for index in range(3)
        ]
        payload["rotation_sigma_degrees"] = [
            math.degrees(math.sqrt(max(0.0, uncertainty.parameters[index * VECTOR_SIZE + index])))
            for index in range(3, 6)
        ]
    else:
        payload["half_widths"] = list(uncertainty.parameters)
        payload["translation_half_width_m"] = list(uncertainty.parameters[:3])
        payload["rotation_half_width_degrees"] = [
            math.degrees(value) for value in uncertainty.parameters[3:]
        ]
    return payload


def _finite_vector(value: Any, length: int, label: str) -> tuple[float, ...]:
    if not isinstance(value, list) or len(value) != length:
        raise ValueError(f"spatial uncertainty {label} must contain {length} numbers")
    if any(isinstance(number, bool) or not isinstance(number, (int, float)) for number in value):
        raise ValueError(f"spatial uncertainty {label} must contain {length} numbers")
    result = tuple(float(number) for number in value)
    if not all(math.isfinite(number) for number in result):
        raise ValueError(f"spatial uncertainty {label} must contain finite numbers")
    return result


def _reject_unknown_fields(value: dict[str, Any], allowed: set[str]) -> None:
    unknown = sorted(set(value) - allowed)
    if unknown:
        raise ValueError(
            f"spatial transform uncertainty has unsupported fields: {', '.join(unknown)}"
        )


def _validate_covariance(covariance: tuple[float, ...]) -> None:
    matrix = _matrix(covariance)
    if any(matrix[index][index] < 0.0 for index in range(VECTOR_SIZE)):
        raise ValueError("spatial uncertainty covariance must have nonnegative variances")
    scale = max(1.0, max(abs(value) for value in covariance))
    tolerance = 1e-10 * scale
    for row in range(VECTOR_SIZE):
        for column in range(VECTOR_SIZE):
            if abs(matrix[row][column] - matrix[column][row]) > tolerance:
                raise ValueError("spatial uncertainty covariance must be symmetric")
    # LDLᵀ accepts positive-semidefinite matrices without adding fictitious jitter.
    diagonal = [0.0] * VECTOR_SIZE
    lower = [[0.0] * VECTOR_SIZE for _ in range(VECTOR_SIZE)]
    for row in range(VECTOR_SIZE):
        lower[row][row] = 1.0
        for column in range(row):
            residual = matrix[row][column] - sum(
                lower[row][index] * lower[column][index] * diagonal[index]
                for index in range(column)
            )
            if abs(diagonal[column]) <= tolerance:
                if abs(residual) > tolerance:
                    raise ValueError("spatial uncertainty covariance must be positive semidefinite")
                lower[row][column] = 0.0
            else:
                lower[row][column] = residual / diagonal[column]
        diagonal[row] = matrix[row][row] - sum(
            lower[row][index] ** 2 * diagonal[index] for index in range(row)
        )
        if diagonal[row] < -tolerance:
            raise ValueError("spatial uncertainty covariance must be positive semidefinite")
        if abs(diagonal[row]) <= tolerance:
            diagonal[row] = 0.0


def _matrix(values: tuple[float, ...]) -> list[list[float]]:
    return [
        list(values[row * VECTOR_SIZE : (row + 1) * VECTOR_SIZE])
        for row in range(VECTOR_SIZE)
    ]


def _transpose(matrix: list[list[float]]) -> list[list[float]]:
    return [[matrix[column][row] for column in range(VECTOR_SIZE)] for row in range(VECTOR_SIZE)]


def _multiply(left: list[list[float]], right: list[list[float]]) -> list[list[float]]:
    return [
        [
            sum(left[row][index] * right[index][column] for index in range(VECTOR_SIZE))
            for column in range(VECTOR_SIZE)
        ]
        for row in range(VECTOR_SIZE)
    ]


def _adjoint(
    position: tuple[float, float, float],
    quaternion: tuple[float, float, float, float],
) -> list[list[float]]:
    rotation = _rotation_matrix(quaternion)
    x, y, z = position
    skew = [[0.0, -z, y], [z, 0.0, -x], [-y, x, 0.0]]
    cross_rotation = [
        [
            sum(skew[row][index] * rotation[index][column] for index in range(3))
            for column in range(3)
        ]
        for row in range(3)
    ]
    return [
        [
            rotation[row][column]
            if row < 3 and column < 3
            else cross_rotation[row][column - 3]
            if row < 3 <= column
            else rotation[row - 3][column - 3]
            if row >= 3 and column >= 3
            else 0.0
            for column in range(VECTOR_SIZE)
        ]
        for row in range(VECTOR_SIZE)
    ]


def _rotation_matrix(quaternion: tuple[float, float, float, float]) -> list[list[float]]:
    x, y, z, w = quaternion
    return [
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ]


__all__ = [
    "BOUNDED_SE3",
    "GAUSSIAN_SE3",
    "PropagatedSpatialUncertainty",
    "compose_uncertainty",
    "normalize_transform_uncertainty",
    "serialize_uncertainty",
    "transform_uncertainty",
]
