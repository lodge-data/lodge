"""The geometry a placement response describes, and what a caller can do with it."""

import uuid
from types import SimpleNamespace

from backend.api.network.site_model_spatial import _geometry_response

PROJECT_ID = uuid.uuid4()
MODEL_ID = uuid.uuid4()


def _glb_geometry(**overrides):
    geometry = {
        "id": uuid.uuid4(),
        "geometry_kind": "glb",
        "source_file_id": uuid.uuid4(),
        "visual_node_bindings": [],
        "bounds_width_m": None,
        "bounds_depth_m": None,
        "bounds_height_m": None,
        "bounds_center_x_m": None,
        "bounds_center_y_m": None,
        "bounds_center_z_m": None,
    }
    geometry.update(overrides)
    return SimpleNamespace(**geometry)


def test_glb_geometry_names_the_file_it_was_bound_from() -> None:
    """A revision re-binds GLB geometry by file, so a reader that cannot see the
    source file cannot write the model back without dropping its geometry."""
    geometry = _glb_geometry()

    response = _geometry_response(
        geometry, project_id=PROJECT_ID, model_id=MODEL_ID, visible_binding_entity_ids=set()
    )

    assert response["kind"] == "glb"
    assert response["source_file_id"] == str(geometry.source_file_id)


def test_box_geometry_has_no_source_file() -> None:
    """Box geometry is parametric, so there is no file to re-bind."""
    geometry = SimpleNamespace(
        id=uuid.uuid4(),
        geometry_kind="box",
        width_m=1.0,
        depth_m=2.0,
        height_m=3.0,
    )

    response = _geometry_response(geometry, project_id=PROJECT_ID, model_id=MODEL_ID)

    assert response == {"kind": "box", "dimensions_m": [1.0, 2.0, 3.0]}


def test_binding_visibility_still_filters_to_entities_the_caller_can_see() -> None:
    """Naming the source file must not widen what bindings a caller is shown."""
    visible = uuid.uuid4()
    hidden = uuid.uuid4()
    geometry = _glb_geometry(
        visual_node_bindings=[
            {"entity_id": str(visible), "node_path": ["a"]},
            {"entity_id": str(hidden), "node_path": ["b"]},
        ]
    )

    response = _geometry_response(
        geometry,
        project_id=PROJECT_ID,
        model_id=MODEL_ID,
        visible_binding_entity_ids={visible},
    )

    assert response["visual_node_bindings"] == [{"entity_id": str(visible), "node_path": ["a"]}]


def test_glb_geometry_from_a_hidden_file_discloses_nothing_about_it() -> None:
    """Bounds, the mesh URL and the file id all describe the source file, so a
    reader who cannot open that file sees a neutral marker instead."""
    geometry = _glb_geometry(
        bounds_width_m=4.0,
        bounds_depth_m=2.0,
        bounds_height_m=3.0,
        bounds_center_x_m=0.0,
        bounds_center_y_m=0.0,
        bounds_center_z_m=1.5,
    )

    response = _geometry_response(
        geometry,
        project_id=PROJECT_ID,
        model_id=MODEL_ID,
        visible_binding_entity_ids=set(),
        hidden_source_file_ids={geometry.source_file_id},
    )

    assert response == {"kind": "box", "dimensions_m": [1.0, 1.0, 1.0], "withheld": True}
