from __future__ import annotations

import json
import struct

import pytest

from integrations.isaac_sim.capture_environment import environment_camera_views
from integrations.isaac_sim.export_environment_glb import apply_material_colors
from integrations.isaac_sim.glb_entity_identity import (
    discover_entity_nodes,
    embed_entity_ids,
    read_glb_document,
    translate_scene_roots,
    validate_relative_usd_asset_path,
    write_glb_document,
)


def _scene_document() -> dict:
    return {
        "scene": 0,
        "scenes": [{"nodes": [0]}],
        "nodes": [
            {"name": "World", "children": [1]},
            {"name": "Building", "children": [2, 4]},
            {"name": "Chair", "children": [3]},
            {"name": "Chair mesh", "mesh": 0},
            {"name": "Table", "mesh": 1},
        ],
    }


def test_environment_views_cover_exterior_and_interior_from_bounds() -> None:
    views = environment_camera_views((-10.0, -5.0, 0.0), (10.0, 5.0, 4.0))

    assert len(views) == 8
    assert len({view.key for view in views}) == 8
    assert any(view.position_m[0] > 10.0 for view in views)
    assert any(view.position_m[1] < -5.0 for view in views)
    assert sum(view.key.startswith("interior_") for view in views) == 4


@pytest.mark.parametrize(
    ("minimum", "maximum"),
    [
        ((0.0, 0.0), (1.0, 1.0)),
        ((0.0, 0.0, 0.0), (0.0, 1.0, 1.0)),
        ((0.0, 0.0, 0.0), (1001.0, 1.0, 1.0)),
        ((0.0, 0.0, 0.0), (float("nan"), 1.0, 1.0)),
    ],
)
def test_environment_views_reject_invalid_bounds(minimum, maximum) -> None:
    with pytest.raises(ValueError):
        environment_camera_views(minimum, maximum)


@pytest.mark.parametrize(
    "value",
    [
        "/Isaac/warehouse.usd",
        "Isaac/../warehouse.usd",
        "../warehouse.usda",
        "Isaac/warehouse.glb",
    ],
)
def test_environment_asset_path_rejects_unbounded_or_non_usd_values(value: str) -> None:
    with pytest.raises(ValueError, match="bounded relative USD"):
        validate_relative_usd_asset_path(value)


def test_environment_asset_path_accepts_installed_relative_usd() -> None:
    value = "Isaac/Environments/Warehouse/full.usd"

    assert validate_relative_usd_asset_path(value) == value


def test_glb_entity_discovery_selects_scene_objects_below_wrapper_nodes() -> None:
    entities = discover_entity_nodes(_scene_document())

    assert [(item.node_index, item.name, item.mesh_count) for item in entities] == [
        (2, "Chair", 1),
        (4, "Table", 1),
    ]


def test_glb_entity_embedding_preserves_binary_chunk() -> None:
    document = _scene_document()
    encoded = json.dumps(document, separators=(",", ":")).encode()
    encoded += b" " * (-len(encoded) % 4)
    remainder = struct.pack("<I4s", 4, b"BIN\x00") + b"mesh"
    payload = (
        struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(encoded) + len(remainder))
        + struct.pack("<I4s", len(encoded), b"JSON")
        + encoded
        + remainder
    )

    annotated = embed_entity_ids(payload, {2: "chair-id", 4: "table-id"})
    parsed, parsed_remainder = read_glb_document(annotated)

    assert parsed["nodes"][2]["extras"]["lodgeEntityId"] == "chair-id"
    assert parsed["nodes"][4]["extras"]["lodgeEntityId"] == "table-id"
    assert parsed_remainder == remainder


def test_glb_root_translation_preserves_binary_chunk() -> None:
    document = _scene_document()
    encoded = json.dumps(document, separators=(",", ":")).encode()
    encoded += b" " * (-len(encoded) % 4)
    remainder = struct.pack("<I4s", 4, b"BIN\x00") + b"mesh"
    payload = (
        struct.pack("<4sII", b"glTF", 2, 12 + 8 + len(encoded) + len(remainder))
        + struct.pack("<I4s", len(encoded), b"JSON")
        + encoded
        + remainder
    )

    translated = translate_scene_roots(payload, (0.0, 1.25, 0.0))
    parsed, parsed_remainder = read_glb_document(translated)

    assert parsed["nodes"][0]["translation"] == [0.0, 1.25, 0.0]
    assert parsed_remainder == remainder


def test_apply_material_colors_restores_only_untextured_defaults() -> None:
    document = {
        "asset": {"version": "2.0"},
        "materials": [
            {"name": "paint"},
            {
                "name": "textured",
                "pbrMetallicRoughness": {"baseColorTexture": {"index": 0}},
            },
            {
                "name": "authored",
                "pbrMetallicRoughness": {"baseColorFactor": [0.2, 0.3, 0.4, 1]},
            },
        ],
    }
    binary = struct.pack("<I4s", 4, b"BIN\x00") + b"data"
    recolored, changed = apply_material_colors(
        write_glb_document(document, binary),
        {
            "paint": (0.1, 0.2, 0.3, 1.0),
            "textured": (0.4, 0.5, 0.6, 1.0),
            "authored": (0.7, 0.8, 0.9, 1.0),
        },
    )
    result, remainder = read_glb_document(recolored)

    assert changed == 1
    assert result["materials"][0]["pbrMetallicRoughness"]["baseColorFactor"] == [
        0.1,
        0.2,
        0.3,
        1.0,
    ]
    assert "baseColorFactor" not in result["materials"][1]["pbrMetallicRoughness"]
    assert result["materials"][2]["pbrMetallicRoughness"]["baseColorFactor"] == [
        0.2,
        0.3,
        0.4,
        1,
    ]
    assert remainder == binary
