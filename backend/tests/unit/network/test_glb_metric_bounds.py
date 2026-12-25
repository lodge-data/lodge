from __future__ import annotations

import json
import struct
import uuid
from types import SimpleNamespace

import pytest

from backend.api.network.site_model_spatial import _geometry_response as live_geometry_response
from backend.api.network.spatial_snapshot_placements import (
    _geometry_response as snapshot_geometry_response,
)
from backend.core.spatial.glb_geometry import (
    glb_node_frames,
    local_bounds,
    parse_glb_scene_geometry,
)
from backend.modules.ontology.spatial.beliefs import box_geometry_dimensions
from backend.scripts.seeds.seed_site_model_demo import _glb


def test_source_scene_bounds_follow_the_rendered_lodge_basis() -> None:
    payload = _glb(boxes=[(0.2, -0.1, 0.0, 2.0, 0.8, 0.7)])

    bounds = local_bounds(parse_glb_scene_geometry(payload))

    assert bounds is not None
    assert bounds.center_m == pytest.approx((0.2, -0.35, -0.1))
    assert bounds.dimensions_m == pytest.approx((2.0, 0.7, 0.8))


def test_bound_node_frame_follows_the_rendered_lodge_basis() -> None:
    payload = _with_root_node(
        _glb(boxes=[(0.0, 0.0, 0.0, 1.0, 1.0, 1.0)]),
        name="CameraMount",
        translation=[1.0, 2.0, 3.0],
    )

    frame = glb_node_frames(payload, node_paths=[["CameraMount"]])[("CameraMount",)]

    assert frame.position_m == pytest.approx((1.0, -3.0, 2.0))
    assert frame.orientation_quaternion == pytest.approx((2**-0.5, 0.0, 0.0, 2**-0.5))


def test_bound_node_frame_rejects_reflected_cad_transform() -> None:
    payload = _with_root_node(
        _glb(boxes=[(0.0, 0.0, 0.0, 1.0, 1.0, 1.0)]),
        name="CameraMount",
        scale=[-1.0, 1.0, 1.0],
    )

    with pytest.raises(ValueError, match="reflected or singular"):
        glb_node_frames(payload, node_paths=[["CameraMount"]])


def _with_root_node(payload: bytes, **updates: object) -> bytes:
    json_length = int.from_bytes(payload[12:16], "little")
    document = json.loads(payload[20 : 20 + json_length].rstrip(b" \x00"))
    document["nodes"][0].update(updates)
    binary_offset = 20 + json_length
    binary_length = int.from_bytes(payload[binary_offset : binary_offset + 4], "little")
    binary = payload[binary_offset + 8 : binary_offset + 8 + binary_length]
    json_bytes = json.dumps(document, separators=(",", ":")).encode()
    json_bytes += b" " * ((4 - len(json_bytes) % 4) % 4)
    total = 12 + 8 + len(json_bytes) + 8 + len(binary)
    return (
        struct.pack("<4sII", b"glTF", 2, total)
        + struct.pack("<I4s", len(json_bytes), b"JSON")
        + json_bytes
        + struct.pack("<I4s", len(binary), b"BIN\0")
        + binary
    )


def test_source_bounds_drive_spatial_belief_scale() -> None:
    entity_id = uuid.uuid4()
    geometry = SimpleNamespace(
        entity_id=entity_id,
        geometry_kind="glb",
        width_m=None,
        depth_m=None,
        height_m=None,
        bounds_width_m=1.2,
        bounds_depth_m=0.7,
        bounds_height_m=0.4,
    )

    assert box_geometry_dimensions([geometry]) == {entity_id: (1.2, 0.7, 0.4)}


def test_frozen_glb_bounds_survive_the_snapshot_render_projection() -> None:
    project_id, model_id, binding_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()

    response = snapshot_geometry_response(
        {
            "kind": "glb",
            "binding_id": str(binding_id),
            "local_bounds_m": {
                "center": [0.0, 0.0, 0.2],
                "dimensions": [0.4, 0.3, 0.4],
                "basis": "source_visual_aabb",
            },
        },
        project_id=project_id,
        model_id=model_id,
        visible_entity_ids=set(),
    )

    assert response["local_bounds_m"] == {
        "center": [0.0, 0.0, 0.2],
        "dimensions": [0.4, 0.3, 0.4],
        "basis": "source_visual_aabb",
    }


def test_live_glb_projection_exposes_the_same_source_bounds() -> None:
    geometry_id, project_id, model_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    geometry = SimpleNamespace(
        id=geometry_id,
        geometry_kind="glb",
        source_file_id=uuid.uuid4(),
        bounds_center_x_m=0.0,
        bounds_center_y_m=-0.2,
        bounds_center_z_m=0.1,
        bounds_width_m=0.4,
        bounds_depth_m=0.5,
        bounds_height_m=0.3,
        visual_node_bindings=[],
    )

    response = live_geometry_response(geometry, project_id=project_id, model_id=model_id)

    assert response["local_bounds_m"] == {
        "center": [0.0, -0.2, 0.1],
        "dimensions": [0.4, 0.5, 0.3],
        "basis": "source_visual_aabb",
    }
