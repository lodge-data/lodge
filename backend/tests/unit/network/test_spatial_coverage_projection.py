"""Deterministic explored-space occupancy and frontier projection."""

from __future__ import annotations

import math
import uuid
from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from backend.modules.ontology.spatial.coverage_projection import (
    CoverageProjectionLimitExceeded,
    CoverageRayEvidence,
    project_spatial_coverage,
)

NOW = datetime(2026, 8, 25, 12, 0, tzinfo=timezone.utc)


def _ray(
    index: int,
    *,
    endpoint_m: tuple[float, float, float],
    terminal_kind: str = "clear",
    confidence: float | None = 0.9,
) -> CoverageRayEvidence:
    return CoverageRayEvidence(
        evidence_id=uuid.UUID(int=index + 1),
        observer_entity_id=uuid.UUID(int=100),
        source_operation_run_id=uuid.UUID(int=200),
        observed_at=NOW + timedelta(seconds=index),
        origin_m=(0.1, 0.1, 0.1),
        endpoint_m=endpoint_m,
        terminal_kind=terminal_kind,  # type: ignore[arg-type]
        confidence=confidence,
        payload_hash=f"{index + 1:064x}",
    )


def test_projection_preserves_unknown_and_marks_only_traversed_cells() -> None:
    projection = project_spatial_coverage(
        [_ray(0, endpoint_m=(2.1, 0.1, 0.1))],
        resolution_m=1.0,
    )

    assert [cell["index"] for cell in projection["cells"]] == [
        [0, 0, 0],
        [1, 0, 0],
        [2, 0, 0],
    ]
    assert {cell["state"] for cell in projection["cells"]} == {"free"}
    assert all(cell["occupied_observation_count"] == 0 for cell in projection["cells"])
    assert [3, 0, 0] not in [cell["index"] for cell in projection["cells"]]
    assert len(projection["frontiers"]) == 3
    assert projection["frontiers"][1]["unknown_face_count"] == 4


@pytest.mark.parametrize(
    ("origin", "endpoint"),
    [
        ((-2.5, -1.8, 0.5), (-1.257, -0.923, 0.5)),
        ((1.8, 1.0, 0.5), (0.6, 1.0, 0.5)),
        ((-0.2, -0.6, 0.5), (-1.4, -1.8, 0.5)),
    ],
)
def test_projection_terminates_on_diagonal_and_negative_rays(
    origin: tuple[float, float, float],
    endpoint: tuple[float, float, float],
) -> None:
    resolution = 0.1
    ray = replace(
        _ray(0, endpoint_m=endpoint),
        origin_m=origin,
    )

    projection = project_spatial_coverage([ray], resolution_m=resolution)

    start_index = tuple(math.floor(value / resolution) for value in origin)
    end_index = tuple(math.floor(value / resolution) for value in endpoint)
    maximum_cells = sum(abs(end_index[axis] - start_index[axis]) for axis in range(3)) + 1
    assert projection["cell_count"] <= maximum_cells
    assert list(end_index) in [cell["index"] for cell in projection["cells"]]


def test_occupied_terminal_is_not_also_projected_as_free() -> None:
    projection = project_spatial_coverage(
        [_ray(0, endpoint_m=(2.1, 0.1, 0.1), terminal_kind="occupied")],
        resolution_m=1.0,
    )

    cells = {tuple(cell["index"]): cell for cell in projection["cells"]}
    assert cells[(0, 0, 0)]["state"] == "free"
    assert cells[(1, 0, 0)]["state"] == "free"
    assert cells[(2, 0, 0)]["state"] == "occupied"
    assert cells[(2, 0, 0)]["free_observation_count"] == 0
    assert tuple(cells[(2, 0, 0)]["index"]) not in {
        tuple(frontier["index"]) for frontier in projection["frontiers"]
    }


def test_conflicting_evidence_remains_observed_but_uncertain() -> None:
    projection = project_spatial_coverage(
        [
            _ray(0, endpoint_m=(0.9, 0.1, 0.1), terminal_kind="occupied"),
            _ray(1, endpoint_m=(0.9, 0.1, 0.1), terminal_kind="clear"),
        ],
        resolution_m=1.0,
    )

    cell = projection["cells"][0]
    assert cell["state"] == "uncertain"
    assert cell["occupancy_probability"] == 0.5
    assert cell["confidence"] == 0.0
    assert cell["observation_count"] == 2
    assert projection["frontiers"] == []


def test_unspecified_confidence_stays_uncertain_until_supported() -> None:
    first = _ray(
        0,
        endpoint_m=(0.9, 0.1, 0.1),
        terminal_kind="occupied",
        confidence=None,
    )
    second = _ray(
        1,
        endpoint_m=(0.9, 0.1, 0.1),
        terminal_kind="occupied",
        confidence=None,
    )

    one_reading = project_spatial_coverage([first], resolution_m=1.0)
    supported = project_spatial_coverage([first, second], resolution_m=1.0)

    assert one_reading["cells"][0]["state"] == "uncertain"
    assert supported["cells"][0]["state"] == "occupied"
    assert supported["cells"][0]["confidence"] > one_reading["cells"][0]["confidence"]


def test_projection_is_content_addressed_and_time_order_independent() -> None:
    first = _ray(0, endpoint_m=(1.1, 0.1, 0.1))
    second = _ray(1, endpoint_m=(0.1, 1.1, 0.1), confidence=None)

    forward = project_spatial_coverage([first, second], resolution_m=0.5)
    reverse = project_spatial_coverage([second, first], resolution_m=0.5)

    assert forward == reverse
    assert len(forward["source_evidence_hash"]) == 64
    assert len(forward["projection_hash"]) == 64


def test_projection_preserves_evidence_derived_observer_tracks() -> None:
    first = _ray(0, endpoint_m=(1.1, 0.1, 0.1))
    repeated_origin = _ray(1, endpoint_m=(0.1, 1.1, 0.1))
    moved = replace(
        _ray(2, endpoint_m=(2.1, 1.1, 0.1)),
        origin_m=(1.1, 0.1, 0.1),
    )

    projection = project_spatial_coverage(
        [moved, repeated_origin, first],
        resolution_m=0.5,
    )

    assert projection["observer_tracks"] == [
        {
            "observer_entity_id": str(first.observer_entity_id),
            "source_operation_run_id": str(first.source_operation_run_id),
            "sample_count": 2,
            "samples": [
                {"observed_at": first.observed_at.isoformat(), "position_m": [0.1, 0.1, 0.1]},
                {"observed_at": moved.observed_at.isoformat(), "position_m": [1.1, 0.1, 0.1]},
            ],
        }
    ]


@pytest.mark.parametrize("resolution", [0.0, 0.019, 2.001, float("nan"), True])
def test_projection_rejects_invalid_resolution(resolution: object) -> None:
    with pytest.raises(ValueError, match="coverage resolution"):
        project_spatial_coverage([], resolution_m=resolution)  # type: ignore[arg-type]


def test_projection_fails_instead_of_truncating_observed_cells() -> None:
    with pytest.raises(CoverageProjectionLimitExceeded, match="observed-cell limit"):
        project_spatial_coverage(
            [_ray(0, endpoint_m=(2.1, 0.1, 0.1))],
            resolution_m=1.0,
            max_cells=2,
        )


def test_projection_bounds_repeated_cell_updates() -> None:
    repeated = [_ray(index, endpoint_m=(2.1, 0.1, 0.1)) for index in range(2)]

    with pytest.raises(CoverageProjectionLimitExceeded, match="cell-update limit"):
        project_spatial_coverage(
            repeated,
            resolution_m=1.0,
            max_updates=5,
        )
