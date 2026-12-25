from __future__ import annotations

import json
import struct
import uuid
from types import SimpleNamespace

import numpy as np
from PIL import Image

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.spatial_inspection_tool import (
    InspectSpatialModelTool,
    ListSpatialModelsTool,
    parse_scan_geometry,
    render_scan_view,
    scan_metrics,
)
from backend.core.agent.spatial_source_staging_tool import StageSpatialModelSourceTool
from backend.models.communications.conversations import Conversation
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project


def test_spatial_model_listing_has_a_strict_empty_contract() -> None:
    schema = ListSpatialModelsTool(None, uuid.uuid4()).schema()["parameters"]

    assert schema == {
        "type": "object",
        "properties": {},
        "required": [],
        "additionalProperties": False,
    }
    inspection = InspectSpatialModelTool(None, uuid.uuid4()).schema()
    assert inspection["parameters"]["required"] == ["site_model_id", "view"]
    assert "list_spatial_models" in inspection["description"]


def _glb(points: np.ndarray, *, indices: np.ndarray | None = None) -> bytes:
    point_bytes = points.astype("<f4").tobytes()
    binary = point_bytes
    views = [{"buffer": 0, "byteOffset": 0, "byteLength": len(point_bytes)}]
    accessors = [{"bufferView": 0, "componentType": 5126, "count": len(points), "type": "VEC3"}]
    primitive: dict = {"attributes": {"POSITION": 0}}
    if indices is not None:
        padding = (-len(binary)) % 4
        binary += b"\0" * padding
        offset = len(binary)
        encoded_indices = indices.astype("<u2").tobytes()
        binary += encoded_indices
        views.append({"buffer": 0, "byteOffset": offset, "byteLength": len(encoded_indices)})
        accessors.append(
            {"bufferView": 1, "componentType": 5123, "count": len(indices), "type": "SCALAR"}
        )
        primitive["indices"] = 1
    document = {
        "asset": {"version": "2.0", "generator": "test-scanner"},
        "scene": 0,
        "scenes": [{"nodes": [1]}],
        "nodes": [
            {"mesh": 0},
            {"translation": [2, 3, 4], "children": [0]},
        ],
        "meshes": [{"primitives": [primitive]}],
        "materials": [{}],
        "textures": [{"source": 0}],
        "buffers": [{"byteLength": len(binary)}],
        "bufferViews": views,
        "accessors": accessors,
    }
    encoded = json.dumps(document, separators=(",", ":")).encode()
    encoded += b" " * ((-len(encoded)) % 4)
    binary += b"\0" * ((-len(binary)) % 4)
    total = 12 + 8 + len(encoded) + 8 + len(binary)
    return (
        struct.pack("<4sII", b"glTF", 2, total)
        + struct.pack("<I4s", len(encoded), b"JSON")
        + encoded
        + struct.pack("<I4s", len(binary), b"BIN\0")
        + binary
    )


def test_parse_scan_geometry_applies_node_transforms_and_counts_triangles() -> None:
    payload = _glb(
        np.array([[0, 0, 0], [1, 0, 0], [0, 2, 0]], dtype=np.float32),
        indices=np.array([0, 1, 2], dtype=np.uint16),
    )

    geometry = parse_scan_geometry(payload)
    metrics = scan_metrics(geometry, payload)

    assert geometry.vertex_count == 3
    assert geometry.triangle_count == 1
    assert geometry.generator == "test-scanner"
    assert metrics["bounds_m"]["minimum"] == [2.0, -4.0, 3.0]
    assert metrics["bounds_m"]["maximum"] == [3.0, -4.0, 5.0]
    assert metrics["material_count"] == 1
    assert metrics["texture_count"] == 1


def test_render_scan_view_returns_agent_inspectable_png() -> None:
    rng = np.random.default_rng(7)
    payload = _glb(rng.normal(size=(500, 3)).astype(np.float32))
    geometry = parse_scan_geometry(payload)

    rendered = render_scan_view(geometry, "top")

    image = Image.open(__import__("io").BytesIO(rendered))
    assert image.format == "PNG"
    assert image.size == (1200, 1200)


def test_render_scan_view_rejects_unknown_view() -> None:
    payload = _glb(np.zeros((3, 3), dtype=np.float32))
    geometry = parse_scan_geometry(payload)

    try:
        render_scan_view(geometry, "perspective")
    except ValueError as exc:
        assert "front, side, top" in str(exc)
    else:
        raise AssertionError("unknown review view was accepted")


def test_spatial_source_staging_attaches_exact_blob_for_next_shell_call(
    monkeypatch,
) -> None:
    project_id = uuid.uuid4()
    conversation_id = uuid.uuid4()
    user_id = uuid.uuid4()
    source_id = uuid.uuid4()
    model_id = uuid.uuid4()
    model = SimpleNamespace(
        id=model_id,
        project_id=project_id,
        status="ready",
        source_file_id=source_id,
        name="Observed kitchen scan",
    )
    source = SimpleNamespace(
        id=source_id,
        project_id=project_id,
        deleted_at=None,
        blob_key="files/exact-scan.glb",
        filename="observed-kitchen.glb",
        content_type="model/gltf-binary",
        size_bytes=20_501_956,
    )
    conversation = SimpleNamespace(id=conversation_id, project_id=project_id)
    project = SimpleNamespace(id=project_id, tenant_id=None)

    class Result:
        def __init__(self, value):
            self.value = value

        def first(self):
            return self.value

    class Session:
        def __init__(self):
            self.exec_count = 0
            self.added = []
            self.committed = False

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return None

        def exec(self, _statement):
            self.exec_count += 1
            return Result(model if self.exec_count == 1 else None)

        def get(self, kind, identifier):
            if kind is FileAsset and identifier == source_id:
                return source
            if kind is Conversation and identifier == conversation_id:
                return conversation
            if kind is Project and identifier == project_id:
                return project
            return None

        def add(self, value):
            self.added.append(value)

        def commit(self):
            self.committed = True

    session = Session()
    monkeypatch.setattr(
        "backend.core.agent.spatial_source_staging_tool.require_project_capabilities",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "backend.core.agent.spatial_source_staging_tool.verify_project_export_controls",
        lambda *_args, **_kwargs: None,
    )
    monkeypatch.setattr(
        "backend.core.agent.spatial_source_staging_tool.record_agent_action",
        lambda *_args, **_kwargs: True,
    )
    tool = StageSpatialModelSourceTool(
        lambda: session,
        project_id,
        user_id=user_id,
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=conversation_id,
            model_id="gpt-test",
            tool_name=tool.name(),
            tool_call_id="call-1",
            turn_index=1,
            user_id=user_id,
        )
    )

    result = tool._run({"site_model_id": str(model_id)})

    assert result["ok"] is True
    assert result["staged_path"] == "inputs/observed-kitchen.glb"
    assert result["size_bytes"] == 20_501_956
    assert result["source_ref"] == {"kind": "file", "id": str(source_id)}
    assert result["_provenance"] == {"emitted": True, "records": 1}
    assert session.committed is True
    assert len(session.added) == 1
    assert session.added[0].asset_id == source_id


def test_spatial_source_staging_is_an_approved_asset_write() -> None:
    tool = StageSpatialModelSourceTool(
        None,
        uuid.uuid4(),
        user_id=uuid.uuid4(),
    )

    assert tool.is_read_only() is False
    assert tool.mutation_kind({}) == "asset_write"
    assert tool.preview({"site_model_id": "model-1"}).reversible is True
    assert tool.schema()["parameters"]["required"] == ["site_model_id"]
