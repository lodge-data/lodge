from __future__ import annotations

import uuid

import pytest

from backend.core.spatial.visual_node_bindings import (
    parse_visual_node_bindings,
    persisted_visual_node_bindings,
)


def test_visual_node_bindings_are_normalized_and_source_validated() -> None:
    camera_id = uuid.uuid4()
    battery_id = uuid.uuid4()
    parsed = parse_visual_node_bindings(
        [
            {"entity_id": str(camera_id), "node_path": ["Vehicle", "Camera"]},
            {"entity_id": str(battery_id), "node_path": ["Vehicle", "Battery"]},
        ]
    )

    assert persisted_visual_node_bindings(
        parsed,
        available_paths=[["Vehicle"], ["Vehicle", "Battery"], ["Vehicle", "Camera"]],
    ) == [
        {"entity_id": str(battery_id), "node_path": ["Vehicle", "Battery"]},
        {"entity_id": str(camera_id), "node_path": ["Vehicle", "Camera"]},
    ]


@pytest.mark.parametrize(
    ("bindings", "message"),
    [
        (
            [
                {"entity_id": str(uuid.uuid4()), "node_path": ["Vehicle"]},
                {"entity_id": str(uuid.uuid4()), "node_path": ["Vehicle"]},
            ],
            "each node path only once",
        ),
        (
            lambda entity_id: [
                {"entity_id": str(entity_id), "node_path": ["Camera"]},
                {"entity_id": str(entity_id), "node_path": ["Battery"]},
            ],
            "each entity only once",
        ),
    ],
)
def test_visual_node_bindings_reject_ambiguous_identity(bindings, message: str) -> None:
    value = bindings(uuid.uuid4()) if callable(bindings) else bindings
    with pytest.raises(ValueError, match=message):
        parse_visual_node_bindings(value)


def test_visual_node_bindings_reject_paths_absent_from_immutable_glb() -> None:
    parsed = parse_visual_node_bindings(
        [{"entity_id": str(uuid.uuid4()), "node_path": ["Missing"]}]
    )
    with pytest.raises(ValueError, match="unavailable GLB node paths"):
        persisted_visual_node_bindings(parsed, available_paths=[["Vehicle"]])
