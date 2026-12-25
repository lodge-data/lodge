from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest

from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_spatial_outcome import (
    SPATIAL_OUTCOME_SCHEMA,
    SPATIAL_VISUAL_OUTCOME_SCHEMA,
    spatial_outcome_result,
    validated_spatial_outcome,
)


def _outcome(entity_id: uuid.UUID, frame_id: uuid.UUID) -> dict[str, object]:
    return {
        "schema": SPATIAL_OUTCOME_SCHEMA,
        "frame_entity_id": str(frame_id),
        "duration_seconds": 2.0,
        "trajectories": [
            {
                "entity_id": str(entity_id),
                "samples": [
                    {"offset_seconds": 0.0, "position_m": [0.0, 0.0, 0.0]},
                    {"offset_seconds": 2.0, "position_m": [1.0, 0.0, 0.0]},
                ],
            }
        ],
    }


def test_validated_spatial_outcome_normalizes_a_scoped_alternate_future() -> None:
    entity_id = uuid.uuid4()
    frame_id = uuid.uuid4()

    result = validated_spatial_outcome(
        {"spatial_outcome": _outcome(entity_id, frame_id)},
        allowed_entity_ids={entity_id},
        root_frame_entity_id=frame_id,
    )

    assert result is not None
    assert result["schema"] == SPATIAL_OUTCOME_SCHEMA
    assert result["trajectories"][0]["entity_id"] == str(entity_id)


@pytest.mark.parametrize("problem", ["entity", "frame", "time", "duplicate", "position"])
def test_validated_spatial_outcome_rejects_unscoped_or_invalid_claims(problem: str) -> None:
    entity_id = uuid.uuid4()
    frame_id = uuid.uuid4()
    payload = _outcome(entity_id, frame_id)
    allowed = {entity_id}
    root = frame_id
    if problem == "entity":
        allowed = {uuid.uuid4()}
    elif problem == "frame":
        root = uuid.uuid4()
    elif problem == "time":
        payload["trajectories"][0]["samples"][1]["offset_seconds"] = 3.0
    elif problem == "duplicate":
        payload["trajectories"].append(payload["trajectories"][0])
    else:
        payload["trajectories"][0]["samples"][1]["position_m"][0] = 1_000_001

    with pytest.raises(OperationValidationError):
        validated_spatial_outcome(
            {"spatial_outcome": payload},
            allowed_entity_ids=allowed,
            root_frame_entity_id=root,
        )


def test_validated_spatial_outcome_ignores_results_without_one() -> None:
    assert (
        validated_spatial_outcome(
            {},
            allowed_entity_ids=set(),
            root_frame_entity_id=uuid.uuid4(),
        )
        is None
    )


def test_spatial_outcome_result_resolves_complete_governed_artifact() -> None:
    entity_id = uuid.uuid4()
    frame_id = uuid.uuid4()
    payload = _outcome(entity_id, frame_id)
    artifact = SimpleNamespace(content_type="application/json", blob_key="files/outcome")

    resolved = spatial_outcome_result(
        {
            "spatial_outcome_artifact": "spatial-outcome.json",
            "output_artifacts": [],
        },
        output_files={"spatial-outcome.json": artifact},
        read_bytes=lambda key: json.dumps(payload).encode() if key == artifact.blob_key else b"",
    )

    assert resolved == {"spatial_outcome": payload}


@pytest.mark.parametrize("problem", ["both", "missing", "content_type", "json", "shape"])
def test_spatial_outcome_result_rejects_invalid_artifact_reference(problem: str) -> None:
    result: dict[str, object] = {"spatial_outcome_artifact": "spatial-outcome.json"}
    artifact = SimpleNamespace(content_type="application/json", blob_key="files/outcome")
    files = {"spatial-outcome.json": artifact}
    payload = b"{}"
    if problem == "both":
        result["spatial_outcome"] = {}
    elif problem == "missing":
        files = {}
    elif problem == "content_type":
        artifact.content_type = "text/plain"
    elif problem == "json":
        payload = b"not-json"
    else:
        payload = b"[]"

    with pytest.raises(OperationValidationError):
        spatial_outcome_result(
            result,
            output_files=files,
            read_bytes=lambda _key: payload,
        )


def test_validated_visual_outcome_binds_articulation_sensors_and_contacts() -> None:
    robot_id = uuid.uuid4()
    sensor_id = uuid.uuid4()
    obstacle_id = uuid.uuid4()
    frame_id = uuid.uuid4()
    payload = _outcome(robot_id, frame_id)
    payload["schema"] = SPATIAL_VISUAL_OUTCOME_SCHEMA
    payload["articulations"] = [
        {
            "entity_id": str(robot_id),
            "nodes": [
                {
                    "node_path": ["robot", "left_arm"],
                    "samples": [
                        {
                            "offset_seconds": 0.0,
                            "position_m": [0.0, 0.0, 0.5],
                            "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                        },
                        {
                            "offset_seconds": 2.0,
                            "position_m": [0.1, 0.0, 0.5],
                            "orientation_quaternion_xyzw": [0.0, 0.0, 0.7071068, 0.7071068],
                        },
                    ],
                }
            ],
        }
    ]
    payload["sensor_views"] = [
        {
            "observer_entity_id": str(sensor_id),
            "local_forward_xyz": [1.0, 0.0, 0.0],
            "samples": [
                {
                    "offset_seconds": offset,
                    "position_m": [0.0, -1.0, 1.0],
                    "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                    "horizontal_field_of_view_degrees": 60.0,
                    "vertical_field_of_view_degrees": 40.0,
                    "range_m": 5.0,
                }
                for offset in (0.0, 2.0)
            ],
        }
    ]
    payload["contacts"] = [
        {
            "offset_seconds": 1.0,
            "entity_ids": [str(robot_id), str(obstacle_id)],
            "position_m": [0.5, 0.0, 0.2],
            "normal_xyz": [1.0, 0.0, 0.0],
            "impulse_newton_seconds": 0.25,
            "kind": "collision",
        }
    ]

    result = validated_spatial_outcome(
        {"spatial_outcome": payload},
        allowed_entity_ids={robot_id, sensor_id, obstacle_id},
        root_frame_entity_id=frame_id,
        allowed_visual_node_paths={robot_id: {("robot", "left_arm")}},
    )

    assert result is not None
    assert result["schema"] == SPATIAL_VISUAL_OUTCOME_SCHEMA
    assert result["articulations"][0]["nodes"][0]["node_path"] == ["robot", "left_arm"]
    assert result["sensor_views"][0]["observer_entity_id"] == str(sensor_id)
    assert result["contacts"][0]["entity_ids"] == [str(robot_id), str(obstacle_id)]


def test_validated_visual_outcome_rejects_undeclared_geometry_nodes() -> None:
    entity_id = uuid.uuid4()
    frame_id = uuid.uuid4()
    payload = _outcome(entity_id, frame_id)
    payload["schema"] = SPATIAL_VISUAL_OUTCOME_SCHEMA
    payload["articulations"] = [
        {
            "entity_id": str(entity_id),
            "nodes": [
                {
                    "node_path": ["robot", "invented_link"],
                    "samples": [
                        {
                            "offset_seconds": offset,
                            "position_m": [0.0, 0.0, 0.0],
                            "orientation_quaternion_xyzw": [0.0, 0.0, 0.0, 1.0],
                        }
                        for offset in (0.0, 2.0)
                    ],
                }
            ],
        }
    ]

    with pytest.raises(OperationValidationError, match="undeclared geometry node"):
        validated_spatial_outcome(
            {"spatial_outcome": payload},
            allowed_entity_ids={entity_id},
            root_frame_entity_id=frame_id,
            allowed_visual_node_paths={entity_id: {("robot", "left_arm")}},
        )


def test_validated_visual_outcome_rejects_self_contact() -> None:
    entity_id = uuid.uuid4()
    frame_id = uuid.uuid4()
    payload = _outcome(entity_id, frame_id)
    payload["schema"] = SPATIAL_VISUAL_OUTCOME_SCHEMA
    payload["contacts"] = [
        {
            "offset_seconds": 1.0,
            "entity_ids": [str(entity_id), str(entity_id)],
            "position_m": [0.0, 0.0, 0.0],
            "kind": "contact",
        }
    ]

    with pytest.raises(OperationValidationError, match="invalid spatial outcome"):
        validated_spatial_outcome(
            {"spatial_outcome": payload},
            allowed_entity_ids={entity_id},
            root_frame_entity_id=frame_id,
        )
