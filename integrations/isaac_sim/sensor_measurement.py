"""Deterministic measurement imperfections for externally resolvable sensors."""

from __future__ import annotations

import hashlib
import math
from dataclasses import dataclass
from typing import Any

MODEL_KIND = "deterministic_bounded_uniform_v1"
MAX_SEED = 2**63 - 1


@dataclass(frozen=True)
class MeasurementModelConfig:
    seed: int | None
    dropout_probability: float
    position_noise_max_m: float

    def report(self) -> dict[str, Any]:
        return {
            "kind": MODEL_KIND if self.seed is not None else "none",
            "seed": self.seed,
            "dropout_probability": self.dropout_probability,
            "position_noise_max_m": self.position_noise_max_m,
        }


@dataclass(frozen=True)
class MeasurementDecision:
    dropped: bool
    position_noise_m: tuple[float, float, float]


def parse_measurement_model(raw: object, *, max_range_m: float) -> MeasurementModelConfig:
    if raw is None:
        return MeasurementModelConfig(
            seed=None,
            dropout_probability=0.0,
            position_noise_max_m=0.0,
        )
    if not isinstance(raw, dict):
        raise ValueError("line-of-sight measurement model must be an object")
    allowed = {"seed", "dropout_probability", "position_noise_max_m"}
    if not set(raw) <= allowed:
        raise ValueError("line-of-sight measurement model has unsupported fields")
    seed = raw.get("seed")
    if not isinstance(seed, int) or isinstance(seed, bool) or not 0 <= seed <= MAX_SEED:
        raise ValueError(f"line-of-sight measurement seed must be between 0 and {MAX_SEED}")
    dropout = _bounded_float(
        raw.get("dropout_probability", 0.0),
        label="dropout probability",
        minimum=0.0,
        maximum=1.0,
    )
    noise = _bounded_float(
        raw.get("position_noise_max_m", 0.0),
        label="position noise",
        minimum=0.0,
        maximum=max_range_m,
    )
    return MeasurementModelConfig(
        seed=seed,
        dropout_probability=dropout,
        position_noise_max_m=noise,
    )


def measurement_decision(
    config: MeasurementModelConfig,
    *,
    observer_entity_id: str,
    sample_sequence: int,
    entity_id: str,
) -> MeasurementDecision:
    if config.seed is None:
        return MeasurementDecision(False, (0.0, 0.0, 0.0))
    key = f"{config.seed}\0{observer_entity_id}\0{sample_sequence}\0{entity_id}"
    dropped = _unit_interval(key, "dropout") < config.dropout_probability
    noise = tuple(
        (2.0 * _unit_interval(key, f"position-{axis}") - 1.0)
        * config.position_noise_max_m
        for axis in range(3)
    )
    return MeasurementDecision(dropped, noise)


def apply_position_noise(
    observation: dict[str, Any], noise_m: tuple[float, float, float]
) -> None:
    position = observation.get("position_m")
    if not isinstance(position, list) or len(position) != 3:
        raise ValueError("sensor observation has no position for measurement noise")
    observation["position_m"] = [
        float(position[axis]) + noise_m[axis] for axis in range(3)
    ]


def _unit_interval(key: str, purpose: str) -> float:
    digest = hashlib.sha256(f"{key}\0{purpose}".encode("utf-8")).digest()
    return int.from_bytes(digest[:8], "big") / 2**64


def _bounded_float(value: object, *, label: str, minimum: float, maximum: float) -> float:
    if isinstance(value, bool):
        raise ValueError(f"line-of-sight measurement {label} must be numeric")
    number = float(value)
    if not math.isfinite(number) or not minimum <= number <= maximum:
        raise ValueError(f"line-of-sight measurement {label} is outside its bounded range")
    return number


__all__ = [
    "MeasurementDecision",
    "MeasurementModelConfig",
    "apply_position_noise",
    "measurement_decision",
    "parse_measurement_model",
]
