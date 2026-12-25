"""Deterministic occupancy and frontier projection from immutable coverage rays."""

from __future__ import annotations

import hashlib
import json
import math
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, Sequence

MIN_COVERAGE_RESOLUTION_METRES = 0.02
MAX_COVERAGE_RESOLUTION_METRES = 2.0
MAX_COVERAGE_PROJECTION_CELLS = 100_000
MAX_COVERAGE_PROJECTION_UPDATES = 2_000_000
DEFAULT_UNSPECIFIED_RAY_CONFIDENCE = 0.6
MIN_SENSOR_RELIABILITY = 0.500001
MAX_SENSOR_RELIABILITY = 0.999999
FREE_PROBABILITY_THRESHOLD = 0.35
OCCUPIED_PROBABILITY_THRESHOLD = 0.65

CellIndex = tuple[int, int, int]
CellState = Literal["free", "occupied", "uncertain"]


class CoverageProjectionLimitExceeded(ValueError):
    """The complete projection cannot fit within its explicit synchronous budget."""


@dataclass(frozen=True)
class CoverageRayEvidence:
    """The immutable fields needed to derive explored-space occupancy."""

    evidence_id: uuid.UUID
    observer_entity_id: uuid.UUID
    source_operation_run_id: uuid.UUID
    observed_at: datetime
    origin_m: tuple[float, float, float]
    endpoint_m: tuple[float, float, float]
    terminal_kind: Literal["clear", "occupied"]
    confidence: float | None
    payload_hash: str


@dataclass
class _CellEvidence:
    log_odds: float = 0.0
    observation_count: int = 0
    free_observation_count: int = 0
    occupied_observation_count: int = 0
    first_observed_at: datetime | None = None
    last_observed_at: datetime | None = None

    def observe(self, *, occupied: bool, confidence: float, observed_at: datetime) -> None:
        reliability = min(
            MAX_SENSOR_RELIABILITY,
            max(MIN_SENSOR_RELIABILITY, confidence),
        )
        update = math.log(reliability / (1.0 - reliability))
        self.log_odds += update if occupied else -update
        self.observation_count += 1
        if occupied:
            self.occupied_observation_count += 1
        else:
            self.free_observation_count += 1
        if self.first_observed_at is None or observed_at < self.first_observed_at:
            self.first_observed_at = observed_at
        if self.last_observed_at is None or observed_at > self.last_observed_at:
            self.last_observed_at = observed_at


def project_spatial_coverage(
    rays: Sequence[CoverageRayEvidence],
    *,
    resolution_m: float,
    max_cells: int = MAX_COVERAGE_PROJECTION_CELLS,
    max_updates: int = MAX_COVERAGE_PROJECTION_UPDATES,
) -> dict[str, Any]:
    """Project observed cells and free-space frontiers without filling unknown volume."""

    resolution = _validate_resolution(resolution_m)
    if (
        isinstance(max_cells, bool)
        or not isinstance(max_cells, int)
        or not 1 <= max_cells <= MAX_COVERAGE_PROJECTION_CELLS
    ):
        raise ValueError(f"max_cells must be between 1 and {MAX_COVERAGE_PROJECTION_CELLS}")
    if (
        isinstance(max_updates, bool)
        or not isinstance(max_updates, int)
        or not 1 <= max_updates <= MAX_COVERAGE_PROJECTION_UPDATES
    ):
        raise ValueError(f"max_updates must be between 1 and {MAX_COVERAGE_PROJECTION_UPDATES}")
    cells: dict[CellIndex, _CellEvidence] = {}
    source_rows: list[tuple[datetime, uuid.UUID, str]] = []
    track_rows: dict[
        tuple[uuid.UUID, uuid.UUID],
        list[tuple[datetime, uuid.UUID, tuple[float, float, float]]],
    ] = {}
    update_count = 0
    for ray in rays:
        _validate_ray(ray)
        observed_at = ray.observed_at.astimezone(timezone.utc)
        traversed = _traversed_cells(ray.origin_m, ray.endpoint_m, resolution)
        update_count += len(traversed)
        if update_count > max_updates:
            raise CoverageProjectionLimitExceeded(
                f"coverage projection exceeds the {max_updates} cell-update limit"
            )
        new_cell_count = sum(cell_index not in cells for cell_index in set(traversed))
        if len(cells) + new_cell_count > max_cells:
            raise CoverageProjectionLimitExceeded(
                f"coverage projection exceeds the {max_cells} observed-cell limit"
            )
        confidence = (
            DEFAULT_UNSPECIFIED_RAY_CONFIDENCE if ray.confidence is None else ray.confidence
        )
        terminal_index = len(traversed) - 1
        for index, cell_index in enumerate(traversed):
            occupied = ray.terminal_kind == "occupied" and index == terminal_index
            cell = cells.setdefault(cell_index, _CellEvidence())
            cell.observe(
                occupied=occupied,
                confidence=confidence,
                observed_at=observed_at,
            )
        source_rows.append((observed_at, ray.evidence_id, ray.payload_hash))
        track_rows.setdefault(
            (ray.observer_entity_id, ray.source_operation_run_id),
            [],
        ).append((observed_at, ray.evidence_id, ray.origin_m))

    serialized_cells = [
        _serialize_cell(index, evidence, resolution) for index, evidence in sorted(cells.items())
    ]
    cell_states = {tuple(cell["index"]): cell["state"] for cell in serialized_cells}
    frontiers = [
        _serialize_frontier(tuple(cell["index"]), cell, cell_states, resolution)
        for cell in serialized_cells
        if cell["state"] == "free"
        and _unknown_neighbor_count(tuple(cell["index"]), cell_states) > 0
    ]
    source_rows.sort(key=lambda item: (item[0], item[1]))
    source_evidence_hash = _sha256(
        [
            {
                "evidence_id": str(evidence_id),
                "observed_at": observed_at.isoformat(),
                "payload_hash": payload_hash,
            }
            for observed_at, evidence_id, payload_hash in source_rows
        ]
    )
    observer_tracks = [
        _serialize_observer_track(observer_id, operation_run_id, samples)
        for (observer_id, operation_run_id), samples in sorted(track_rows.items())
    ]
    projection_body = {
        "algorithm": "lodge.coverage-occupancy.v1",
        "resolution_m": resolution,
        "source_evidence_hash": source_evidence_hash,
        "ray_count": len(source_rows),
        "cell_update_count": update_count,
        "cell_count": len(serialized_cells),
        "frontier_count": len(frontiers),
        "observer_tracks": observer_tracks,
        "cells": serialized_cells,
        "frontiers": frontiers,
    }
    return {
        **projection_body,
        "projection_hash": _sha256(projection_body),
    }


def _serialize_observer_track(
    observer_entity_id: uuid.UUID,
    source_operation_run_id: uuid.UUID,
    rows: list[tuple[datetime, uuid.UUID, tuple[float, float, float]]],
) -> dict[str, Any]:
    samples: list[dict[str, Any]] = []
    previous_position: tuple[float, float, float] | None = None
    for observed_at, _, position in sorted(rows):
        if position == previous_position:
            continue
        samples.append(
            {
                "observed_at": observed_at.isoformat(),
                "position_m": list(position),
            }
        )
        previous_position = position
    return {
        "observer_entity_id": str(observer_entity_id),
        "source_operation_run_id": str(source_operation_run_id),
        "sample_count": len(samples),
        "samples": samples,
    }


def _validate_resolution(value: float) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError("coverage resolution must be a finite number")
    resolution = float(value)
    if not math.isfinite(resolution) or not (
        MIN_COVERAGE_RESOLUTION_METRES <= resolution <= MAX_COVERAGE_RESOLUTION_METRES
    ):
        raise ValueError(
            "coverage resolution must be between "
            f"{MIN_COVERAGE_RESOLUTION_METRES:g} and "
            f"{MAX_COVERAGE_RESOLUTION_METRES:g} metres"
        )
    return resolution


def _validate_ray(ray: CoverageRayEvidence) -> None:
    if ray.observed_at.tzinfo is None or ray.observed_at.utcoffset() is None:
        raise ValueError("coverage ray time must include a timezone")
    coordinates = (*ray.origin_m, *ray.endpoint_m)
    if not all(math.isfinite(value) for value in coordinates):
        raise ValueError("coverage ray coordinates must be finite")
    if ray.origin_m == ray.endpoint_m:
        raise ValueError("coverage ray must have nonzero length")
    if ray.terminal_kind not in {"clear", "occupied"}:
        raise ValueError("coverage ray terminal kind must be clear or occupied")
    if ray.confidence is not None and (
        not math.isfinite(ray.confidence) or not 0 <= ray.confidence <= 1
    ):
        raise ValueError("coverage ray confidence must be between zero and one")
    if len(ray.payload_hash) != 64 or any(
        character not in "0123456789abcdef" for character in ray.payload_hash
    ):
        raise ValueError("coverage ray payload hash must be lowercase SHA-256")


def _traversed_cells(
    origin_m: tuple[float, float, float],
    endpoint_m: tuple[float, float, float],
    resolution_m: float,
) -> list[CellIndex]:
    current = [math.floor(value / resolution_m) for value in origin_m]
    destination: CellIndex = (
        math.floor(endpoint_m[0] / resolution_m),
        math.floor(endpoint_m[1] / resolution_m),
        math.floor(endpoint_m[2] / resolution_m),
    )
    cells: list[CellIndex] = [(current[0], current[1], current[2])]
    if cells[0] == destination:
        return cells
    direction = [endpoint_m[axis] - origin_m[axis] for axis in range(3)]
    step = [1 if value > 0 else -1 if value < 0 else 0 for value in direction]
    t_delta = [resolution_m / abs(value) if value else math.inf for value in direction]
    t_max = []
    for axis in range(3):
        if step[axis] == 0:
            t_max.append(math.inf)
            continue
        boundary = (current[axis] + (1 if step[axis] > 0 else 0)) * resolution_m
        t_max.append((boundary - origin_m[axis]) / direction[axis])
    while (current[0], current[1], current[2]) != destination:
        active_crossings = [
            t_max[axis] if current[axis] != destination[axis] else math.inf for axis in range(3)
        ]
        next_crossing = min(active_crossings)
        for axis in range(3):
            if math.isclose(
                active_crossings[axis],
                next_crossing,
                rel_tol=0.0,
                abs_tol=1e-12,
            ):
                current[axis] += step[axis]
                t_max[axis] += t_delta[axis]
        cells.append((current[0], current[1], current[2]))
    return cells


def _serialize_cell(
    index: CellIndex,
    evidence: _CellEvidence,
    resolution_m: float,
) -> dict[str, Any]:
    probability = _occupancy_probability(evidence.log_odds)
    state: CellState
    if probability <= FREE_PROBABILITY_THRESHOLD:
        state = "free"
    elif probability >= OCCUPIED_PROBABILITY_THRESHOLD:
        state = "occupied"
    else:
        state = "uncertain"
    assert evidence.first_observed_at is not None
    assert evidence.last_observed_at is not None
    return {
        "index": list(index),
        "center_m": [round((value + 0.5) * resolution_m, 9) for value in index],
        "state": state,
        "occupancy_probability": round(probability, 9),
        "confidence": round(abs((2.0 * probability) - 1.0), 9),
        "observation_count": evidence.observation_count,
        "free_observation_count": evidence.free_observation_count,
        "occupied_observation_count": evidence.occupied_observation_count,
        "first_observed_at": evidence.first_observed_at.isoformat(),
        "last_observed_at": evidence.last_observed_at.isoformat(),
    }


def _occupancy_probability(log_odds: float) -> float:
    if log_odds >= 0:
        decay = math.exp(-log_odds)
        return 1.0 / (1.0 + decay)
    growth = math.exp(log_odds)
    return growth / (1.0 + growth)


def _serialize_frontier(
    index: CellIndex,
    cell: dict[str, Any],
    states: dict[CellIndex, CellState],
    resolution_m: float,
) -> dict[str, Any]:
    return {
        "index": list(index),
        "center_m": [round((value + 0.5) * resolution_m, 9) for value in index],
        "confidence": cell["confidence"],
        "unknown_face_count": _unknown_neighbor_count(index, states),
    }


def _unknown_neighbor_count(
    index: CellIndex,
    states: dict[CellIndex, CellState],
) -> int:
    return sum(neighbor not in states for neighbor in _face_neighbors(index))


def _face_neighbors(index: CellIndex) -> tuple[CellIndex, ...]:
    x, y, z = index
    return (
        (x - 1, y, z),
        (x + 1, y, z),
        (x, y - 1, z),
        (x, y + 1, z),
        (x, y, z - 1),
        (x, y, z + 1),
    )


def _sha256(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


__all__ = [
    "CoverageProjectionLimitExceeded",
    "CoverageRayEvidence",
    "MAX_COVERAGE_PROJECTION_CELLS",
    "MAX_COVERAGE_PROJECTION_UPDATES",
    "MAX_COVERAGE_RESOLUTION_METRES",
    "MIN_COVERAGE_RESOLUTION_METRES",
    "project_spatial_coverage",
]
