import importlib.util
import json
import sys
import types
from pathlib import Path

import pytest


def _load_publisher():
    path = Path(__file__).parents[4] / "scripts" / "spatial" / "publish-spatial-cad.py"
    spec = importlib.util.spec_from_file_location("publish_spatial_cad", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_capability_publisher_materializes_entity_owned_glbs(tmp_path, monkeypatch):
    calls = []

    def call(name, arguments):
        calls.append((name, arguments))
        if name == "query_ontology_workspace":
            if arguments["action"] == "list_workspaces":
                return {"rows": [{"id": "workspace-1", "name": "Kitchen"}]}
            return {"rows": [{"name": "room"}]}
        if name == "control_ontology_workspace":
            return {"action": "create_entity_type", "entity_type": {"name": "chair"}}
        if name == "materialize_ontology_records":
            return {
                "ok": True,
                "entities": [
                    {"type": "room", "name": "Floor", "entity_id": "entity-floor"},
                    {"type": "chair", "name": "Chair", "entity_id": "entity-chair"},
                ],
            }
        if name == "materialize_artifact":
            return {"asset": {"asset_id": f"file-{len([c for c in calls if c[0] == name])}"}}
        if name == "refine_spatial_reconstruction":
            return {"ok": True, "site_model_id": "revision-1", "entity_count": 2}
        raise AssertionError(name)

    monkeypatch.setitem(sys.modules, "lodge_agent", types.SimpleNamespace(call=call))
    monkeypatch.setenv("LODGE_CAPABILITY_SOCKET", "/tmp/capability.sock")
    entities = []
    for index, (entity_type, name) in enumerate((("room", "Floor"), ("chair", "Chair"))):
        geometry_name = f"{index}.glb"
        (tmp_path / geometry_name).write_bytes(b"glTF")
        entities.append(
            {
                "entity_type": entity_type,
                "name": name,
                "geometry_path": geometry_name,
                "position_m": [0, 0, 0],
                "orientation_degrees": [0, 0, 0],
                "confidence": 0.9,
                "evidence": {"method": "test"},
                "size_m": [1, 2, 3],
            }
        )
    (tmp_path / "cad-manifest.json").write_text(
        json.dumps(
            {
                "name": "Measured kitchen CAD",
                "source_model_id": "source-model",
                "entities": entities,
            }
        )
    )

    receipt = _load_publisher().publish(tmp_path, tmp_path / "receipt.json")

    assert receipt["revision"]["site_model_id"] == "revision-1"
    assert len(receipt["uploads"]) == 2
    assert [name for name, _ in calls].count("materialize_artifact") == 2
    create_type = next(
        arguments for name, arguments in calls if name == "control_ontology_workspace"
    )
    assert create_type["workspace_id"] == "workspace-1"
    refine = next(arguments for name, arguments in calls if name == "refine_spatial_reconstruction")
    assert [item["geometry_file_id"] for item in refine["entities"]] == ["file-1", "file-2"]


def test_publisher_rejects_geometry_outside_manifest_directory(tmp_path):
    outside = tmp_path.parent / "outside.glb"
    outside.write_bytes(b"glTF")

    with pytest.raises(ValueError, match="escapes the manifest directory"):
        _load_publisher()._manifest_path(tmp_path, "../outside.glb")
