from __future__ import annotations

import hashlib
import json
import uuid
from types import SimpleNamespace

import pytest

from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.external_task_reconstruction import (
    _load_proposal,
    _resolve_specs,
    parse_reconstruction_projection_config,
)


def _entity(entity_id: uuid.UUID, **geometry: object) -> dict[str, object]:
    return {
        "entity_id": str(entity_id),
        "name": "Measured object",
        "position_m": [1.0, 2.0, 3.0],
        "orientation_degrees": [0.0, 0.0, 0.0],
        "confidence": 0.9,
        "evidence": "calibrated observation",
        **geometry,
    }


def test_reconstruction_projection_config_is_explicit_and_exact() -> None:
    assert parse_reconstruction_projection_config({}) is None
    assert parse_reconstruction_projection_config(
        {
            "result_projection": {
                "kind": "spatial_reconstruction",
                "artifact": "reconstruction.json",
            }
        }
    ) == {"kind": "spatial_reconstruction", "artifact": "reconstruction.json"}

    with pytest.raises(OperationValidationError, match="invalid shape"):
        parse_reconstruction_projection_config(
            {
                "result_projection": {
                    "kind": "spatial_reconstruction",
                    "artifact": "reconstruction.json",
                    "file_id": str(uuid.uuid4()),
                }
            }
        )


def test_reconstruction_specs_only_use_task_entities_and_named_outputs() -> None:
    entity_id = uuid.uuid4()
    geometry_file_id = uuid.uuid4()
    geometry_file = SimpleNamespace(
        id=geometry_file_id,
        content_type="model/gltf-binary",
    )
    proposal = {
        "entities": [_entity(entity_id, geometry_artifact="object.glb")],
    }
    specs = _resolve_specs(
        proposal,
        allowed_entity_ids={entity_id},
        output_files={"object.glb": geometry_file},
    )
    assert specs[0]["geometry_file_id"] == str(geometry_file_id)
    assert "geometry_artifact" not in specs[0]

    with pytest.raises(OperationValidationError, match="outside the task"):
        _resolve_specs(
            {"entities": [_entity(uuid.uuid4(), dimensions_m=[1, 1, 1])]},
            allowed_entity_ids={entity_id},
            output_files={},
        )


def test_reconstruction_specs_preserve_explicit_render_mode() -> None:
    entity_id = uuid.uuid4()
    specs = _resolve_specs(
        {
            "entities": [
                _entity(
                    entity_id,
                    dimensions_m=[1, 1, 1],
                    render_mode="reconstruction_only",
                )
            ]
        },
        allowed_entity_ids={entity_id},
        output_files={},
    )

    assert specs[0]["render_mode"] == "reconstruction_only"


def test_reconstruction_specs_bind_named_glb_nodes_only_to_task_entities() -> None:
    assembly_id = uuid.uuid4()
    camera_id = uuid.uuid4()
    geometry_file = SimpleNamespace(
        id=uuid.uuid4(),
        content_type="model/gltf-binary",
    )
    proposal = {
        "entities": [
            _entity(
                assembly_id,
                geometry_artifact="assembly.glb",
                visual_node_bindings=[
                    {"entity_id": str(camera_id), "node_path": ["Vehicle", "Camera"]}
                ],
            )
        ]
    }

    specs = _resolve_specs(
        proposal,
        allowed_entity_ids={assembly_id, camera_id},
        output_files={"assembly.glb": geometry_file},
    )
    assert specs[0]["visual_node_bindings"] == [
        {"entity_id": str(camera_id), "node_path": ["Vehicle", "Camera"]}
    ]

    with pytest.raises(OperationValidationError, match="outside the task"):
        _resolve_specs(
            proposal,
            allowed_entity_ids={assembly_id},
            output_files={"assembly.glb": geometry_file},
        )


def test_reconstruction_proposal_rejects_duplicate_json_keys(monkeypatch) -> None:
    content = (
        b'{"schema":"lodge.spatial-reconstruction.v1",'
        b'"schema":"lodge.spatial-reconstruction.v1",'
        b'"revision_name":"duplicate","entities":[]}'
    )
    monkeypatch.setattr(
        "backend.modules.ontology.operations.external_task_reconstruction.get_object_storage",
        lambda: SimpleNamespace(get=lambda _key: content),
    )
    file = SimpleNamespace(
        size_bytes=len(content),
        content_hash=hashlib.sha256(content).hexdigest(),
        blob_key="files/proposal.json",
    )
    with pytest.raises(OperationValidationError, match="unique-key JSON"):
        _load_proposal(file)


def test_reconstruction_proposal_accepts_explicit_geometry_observation_time(monkeypatch) -> None:
    content = json.dumps(
        {
            "schema": "lodge.spatial-reconstruction.v1",
            "revision_name": "Observed reconstruction",
            "observed_at": "2026-08-25T15:30:00Z",
            "entities": [],
        },
        separators=(",", ":"),
    ).encode()
    monkeypatch.setattr(
        "backend.modules.ontology.operations.external_task_reconstruction.get_object_storage",
        lambda: SimpleNamespace(get=lambda _key: content),
    )
    file = SimpleNamespace(
        size_bytes=len(content),
        content_hash=hashlib.sha256(content).hexdigest(),
        blob_key="files/proposal.json",
    )

    assert _load_proposal(file)["observed_at"] == "2026-08-25T15:30:00Z"
