"""Bundle exports preserve authored content for every newly covered asset kind."""

from __future__ import annotations

import json
import uuid
from types import SimpleNamespace

import pytest

from backend.modules.assets import AssetKind
from backend.modules.lineage.bundle.serializers import SerializeError, serialize_asset

pytestmark = pytest.mark.unit


def _asset(**fields):
    return SimpleNamespace(id=uuid.uuid4(), project_id=uuid.uuid4(), **fields)


def _export_json(kind: AssetKind, asset: SimpleNamespace) -> dict:
    serialized = serialize_asset(object(), kind, asset)
    assert serialized.extension == ".json"
    return json.loads(serialized.content)


def test_app_and_video_workspace_export_complete_authored_content() -> None:
    source = "export const report = " + "x" * 100_000
    app = _asset(
        name="Analysis app",
        description="Interactive analysis",
        revision=3,
        source_files={"src/report.ts": source},
        source_directories=["src"],
        dependencies={"react": "18.0.0"},
    )
    app_payload = _export_json(AssetKind.APP_WORKSPACE, app)
    assert app_payload["source_files"]["src/report.ts"] == source
    assert app_payload["dependencies"] == {"react": "18.0.0"}

    transcript = "segment " * 20_000
    video_workspace = _asset(
        video_id=uuid.uuid4(),
        name="Review",
        description=None,
        transcript_text=transcript,
        annotations_json=[{"start_seconds": 2, "label": "Opening"}],
        settings_json={"playback_rate": 1.5},
    )
    video_payload = _export_json(AssetKind.VIDEO_WORKSPACE, video_workspace)
    assert video_payload["transcript_text"] == transcript
    assert video_payload["annotations"] == video_workspace.annotations_json


def test_model_operation_and_ontology_workspace_export_their_content() -> None:
    model = _asset(
        name="Classifier",
        description=None,
        task_type="classification",
        target_column="outcome",
        entity_key_column="subject_id",
        event_time_column=None,
        input_schema={"fields": ["subject_id", "signal"]},
        output_schema={"fields": ["outcome"]},
        training_spec={"source_table": "table-1"},
        release_policy={"minimum_accuracy": 0.9},
        config_version=4,
    )
    model_payload = _export_json(AssetKind.MODEL, model)
    assert model_payload["training_spec"] == model.training_spec
    assert model_payload["release_policy"] == model.release_policy

    operation = _asset(
        operation_type_id=uuid.uuid4(),
        target_entity_id=uuid.uuid4(),
        target_entity_ids=[],
        status="succeeded",
        parameters={"requested_state": "approved"},
        policy_decision={"allowed": True},
        result={"applied": True, "evidence": ["source-1"]},
        error=None,
        source_refs=[{"asset_id": "source-1"}],
        proposed_by=None,
        approved_by=None,
        approved_at=None,
        executed_by=None,
        executed_at=None,
    )
    operation_payload = _export_json(AssetKind.ONTOLOGY_OPERATION, operation)
    assert operation_payload["parameters"] == operation.parameters
    assert operation_payload["result"] == operation.result
    assert operation_payload["source_refs"] == operation.source_refs

    workspace = _asset(
        name="Ontology review",
        description="Vocabulary",
        settings_json={"active_entity_type": "person"},
    )
    workspace_payload = _export_json(AssetKind.ONTOLOGY_WORKSPACE, workspace)
    assert workspace_payload["settings_json"] == workspace.settings_json


def test_video_exports_source_bytes_and_rejects_cross_project_files(monkeypatch) -> None:
    from backend.modules import object_storage

    project_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    source_id = uuid.uuid4()
    source = SimpleNamespace(
        id=source_id,
        project_id=project_id,
        tenant_id=tenant_id,
        blob_key="videos/source.mp4",
        filename="source.mp4",
    )
    video = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=project_id,
        tenant_id=tenant_id,
        source_file_id=source_id,
    )
    session = SimpleNamespace(get=lambda _model, _id: source)
    storage = SimpleNamespace(get=lambda _key: b"original-video-bytes")
    monkeypatch.setattr(object_storage, "get_object_storage", lambda: storage)

    serialized = serialize_asset(session, AssetKind.VIDEO, video)
    assert serialized.extension == ".mp4"
    assert serialized.content == b"original-video-bytes"

    source.project_id = uuid.uuid4()
    with pytest.raises(SerializeError, match="no accessible stored source file"):
        serialize_asset(session, AssetKind.VIDEO, video)
