"""Publications, the Model workspace and complete model histories through Library transfers."""

import hashlib
import io
import json
import os
import uuid
import zipfile
from unittest.mock import patch

import pandas as pd
import pytest
from fastapi import HTTPException

from backend.config import settings
from backend.core.middleware.principal_context import principal_scope
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelRun, ModelVersion
from backend.models.modeling.tracking import ModelRunMetric
from backend.models.publishing import PublishedDataset
from backend.models.tables.data_tables import DataTable
from backend.modules.library.operations import ItemRef
from backend.modules.library.transfers.admission import source_or_404
from backend.modules.library.transfers.archive_content import export_entry
from backend.modules.library.transfers.archive_io import ArchiveWriter
from backend.modules.library.transfers.control import PlannedEntry
from backend.modules.modeling.snapshot_access import register_run
from backend.modules.modeling.snapshot_inputs import prepare_run_inputs
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.tests.api.admin.duckdb_query_layer_test_helpers import ingest
from backend.tests.integration.network.test_library_archive_conversation import (
    archive_actor as archive_actor,
)
from backend.tests.support.model_bundle_jobs import install_bundle_job_worker
from backend.tests.support.model_runner_fixtures import (
    bundle_bytes,
    create_video_model,
    register,
    self_hosted_profile,
    upload_file,
)
from backend.workers import access_context

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("async_redis", "_bundle_jobs_reach_the_worker"),
]


@pytest.fixture
def _bundle_jobs_reach_the_worker(monkeypatch, db_session, session_factory) -> None:
    """Registering a model bundle queues a job; let ``register`` run it."""
    install_bundle_job_worker(monkeypatch, db_session, session_factory)


def _export(session, project, actor, kind, identity, *, during=None):
    output = io.BytesIO()
    original = ArchiveWriter.json

    def json_then_change(writer, path, value):
        original(writer, path, value)
        if during is not None:
            during()

    with zipfile.ZipFile(output, "w") as archive:
        writer = ArchiveWriter(archive, lambda: None)
        if during is not None:
            writer.json = lambda path, value: json_then_change(writer, path, value)
        receipt = export_entry(
            session,
            project.id,
            actor,
            PlannedEntry(0, kind, identity, None, None, "Item", "Item"),
            writer,
        )
    with zipfile.ZipFile(output) as archive:
        return {name: archive.read(name) for name in archive.namelist()}, receipt


def _publication(session, project, publisher):
    row = PublishedDataset(
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_type="network",
        source_id=uuid.uuid4(),
        source_name_at_publish="Network",
        published_by=publisher.id,
        visibility="org",
        label="Complete snapshot",
        payload={"nodes": ["完整" * 2000], "source_kind": "entities"},
        citation_metadata={"title": "Snapshot"},
    )
    session.add(row)
    session.flush()
    return row


def test_publication_downloads_its_complete_snapshot_and_refuses_copy(
    db_session, project, admin_user, archive_actor
):
    source = _publication(db_session, project, admin_user)
    content, receipt = _export(db_session, project, archive_actor, "published_dataset", source.id)
    publication = json.loads(content["Item/publication.json"])
    assert publication["payload"] == source.payload
    assert publication["citation_metadata"] == {"title": "Snapshot"}
    assert publication["source_kind"] == "entities"
    with pytest.raises(HTTPException) as refused:
        source_or_404(
            db_session,
            project.id,
            archive_actor,
            ItemRef("published_dataset", source.id),
            copy=True,
        )
    assert refused.value.status_code == 422 and "citation" in refused.value.detail


def test_publication_withdrawn_during_export_is_not_published(
    db_session, project, admin_user, archive_actor
):
    source = _publication(db_session, project, admin_user)
    other = User(
        email=f"other-{uuid.uuid4().hex}@example.test",
        display_name="Other",
        tenant_id=project.tenant_id,
        is_active=True,
    )
    db_session.add(other)
    db_session.flush()

    def make_personal():
        source.visibility, source.published_by = "personal", other.id
        db_session.add(source)
        db_session.flush()

    with pytest.raises(HTTPException) as refused:
        _export(
            db_session, project, archive_actor, "published_dataset", source.id, during=make_personal
        )
    assert refused.value.status_code == 404


def _model_with_history(db_session, project, admin_user, admin_client, table_id):
    created = create_video_model(admin_client, project)
    model_id = uuid.UUID(created["id"])
    bundle = bundle_bytes()
    file_id = upload_file(admin_client, project, "bundle.tar.gz", bundle, "application/gzip")
    registered = register(admin_client, created["id"], file_id)
    assert registered.status_code == 201, registered.text
    version = db_session.get(ModelVersion, uuid.UUID(registered.json()["id"]))
    profile, _ = self_hosted_profile(db_session, project, admin_user)
    run_id = uuid.uuid4()
    manifest = json.dumps({"run_id": str(run_id), "inputs": "完整" * 100}).encode()
    with project_storage_scope(project.tenant_id, project.id):
        storage = get_object_storage()
        storage.put(f"models/runs/{run_id}/input.json", manifest)
        storage.put(f"models/runs/{run_id}/outputs/logs/run.log", b"complete log\n" * 1000)
    table = db_session.get(DataTable, table_id)
    run = ModelRun(
        id=run_id,
        tenant_id=project.tenant_id,
        project_id=project.id,
        model_id=model_id,
        run_kind="evaluate",
        status="queued" if table is not None else "succeeded",
        phase="admitted",
        compute_profile_id=profile.id,
        max_runtime_seconds=600,
        provider="self_hosted",
        input_bindings=[
            {
                "role": "context",
                "kind": "datatable",
                "table_id": str(table_id),
                "transaction_id": str(
                    table.live_transaction_id if table is not None else uuid.uuid4()
                ),
            }
        ],
        run_spec={"run_id": str(run_id)},
        input_manifest_key=f"models/runs/{run_id}/input.json",
        input_manifest_sha256=hashlib.sha256(manifest).hexdigest(),
        output_prefix=f"models/runs/{run_id}/outputs",
        reserved_cost_microusd=1,
        requested_by=admin_user.id,
        admitted_at=utcnow(),
    )
    db_session.add(run)
    db_session.flush()
    if table is not None:
        register_run(db_session, run)
        run.status, run.phase = "provisioning", "staging_inputs"
        db_session.add(run)
        db_session.flush()
        with (
            principal_scope(None),
            patch.object(access_context, "_worker_pid", os.getpid()),
            access_context.scheduler_access_scope(),
        ):
            prepare_run_inputs(db_session, run)
        run.status, run.phase = "succeeded", "completed"
        db_session.add(run)
        db_session.flush()
    db_session.add(
        ModelRunMetric(
            tenant_id=project.tenant_id,
            run_id=run_id,
            name="loss",
            step=1,
            value=0.5,
            logged_at=utcnow(),
        )
    )
    db_session.flush()
    return model_id, version, bundle, run_id


def test_model_download_includes_versions_runs_and_their_histories(
    db_session, project, admin_user, admin_client, archive_actor, monkeypatch, tmp_path
):
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    table = ingest(db_session, project, pd.DataFrame({"a": [1, 2]}), "run_input")
    model_id, version, bundle, run_id = _model_with_history(
        db_session, project, admin_user, admin_client, table.id
    )
    content, receipt = _export(db_session, project, archive_actor, "model", model_id)
    versions = json.loads(content["Item/versions.json"])
    assert [entry["id"] for entry in versions] == [str(version.id)]
    assert content[f"Item/versions/{version.id}/bundle"] == bundle
    runs = json.loads(content["Item/runs.json"])
    assert [entry["id"] for entry in runs] == [str(run_id)]
    assert "provider_state" not in runs[0]
    assert json.loads(content[f"Item/runs/{run_id}/input-manifest.json"])["run_id"] == str(run_id)
    assert content[f"Item/runs/{run_id}/outputs/logs/run.log"] == b"complete log\n" * 1000
    assert json.loads(content[f"Item/runs/{run_id}/metrics.json"])[0]["value"] == 0.5
    assert {"type": "datatable", "id": str(table.id)} in receipt["references"]


def test_model_download_refuses_uncertified_legacy_run_input(
    db_session, project, admin_user, admin_client, archive_actor, monkeypatch, tmp_path
):
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    model_id, *_ = _model_with_history(db_session, project, admin_user, admin_client, uuid.uuid4())
    with pytest.raises(HTTPException) as refused:
        _export(db_session, project, archive_actor, "model", model_id)
    assert refused.value.status_code == 409
    assert refused.value.detail["code"] == "model_access_evidence_missing"


def test_model_workspace_downloads_through_the_library_entry(
    db_session, project, admin_user, admin_client, archive_actor, monkeypatch, tmp_path
):
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    table = ingest(db_session, project, pd.DataFrame({"a": [1]}), "studio_input")
    model_id, version, bundle, run_id = _model_with_history(
        db_session, project, admin_user, admin_client, table.id
    )
    content, receipt = _export(db_session, project, archive_actor, "model_studio", project.id)
    assert [entry["id"] for entry in json.loads(content["Item/models.json"])] == [str(model_id)]
    assert content[f"Item/models/{model_id}/versions/{version.id}/bundle"] == bundle
    assert {"type": "model_studio", "id": str(project.id)} not in receipt["references"]
    assert {"type": "model", "id": str(model_id)} in receipt["references"]
    with pytest.raises(HTTPException) as refused:
        source_or_404(
            db_session, project.id, archive_actor, ItemRef("model_studio", project.id), copy=True
        )
    assert refused.value.status_code == 422


def test_conversation_downloads_through_the_library_entry_and_refuses_copy(
    db_session, project, admin_user, archive_actor
):
    from backend.tests.integration.network.test_library_archive_conversation import _conversation

    source = _conversation(db_session, project, admin_user)
    content, receipt = _export(db_session, project, archive_actor, "conversation", source.id)
    assert any(name.startswith("Item/") for name in content)
    assert {"type": "conversation", "id": str(source.id)} not in receipt["references"]
    with pytest.raises(HTTPException) as refused:
        source_or_404(
            db_session, project.id, archive_actor, ItemRef("conversation", source.id), copy=True
        )
    assert refused.value.status_code == 422
