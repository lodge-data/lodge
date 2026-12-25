"""Model Workspace archives preserve complete authored sources under live admission."""

import io
import json
import uuid
import zipfile

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session

from backend.config import settings
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.base import utcnow
from backend.models.modeling.lifecycle import ModelAsset, ModelVersion
from backend.models.project_branches import ProjectBranch
from backend.modules.library.transfers.archive_io import ArchiveWriter
from backend.modules.library.transfers.archive_model_studio import export_model_studio
from backend.modules.modeling.source_draft import source_key
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.tests.api.modeling.test_model_source import _put, _start
from backend.tests.integration.network.test_library_archive_conversation import (
    archive_actor as archive_actor,
)
from backend.tests.support.model_bundle_jobs import install_bundle_job_worker
from backend.tests.support.model_runner_fixtures import (
    CARD,
    MANIFEST,
    create_video_model,
    register,
    upload_file,
)
from backend.tests.support.owner_privileges import schema_owner

pytestmark = [
    pytest.mark.integration,
    pytest.mark.usefixtures("async_redis", "_bundle_jobs_reach_the_worker"),
]


@pytest.fixture
def _bundle_jobs_reach_the_worker(monkeypatch, db_session, session_factory) -> None:
    """Registering a model bundle queues a job; let ``register`` run it."""
    install_bundle_job_worker(monkeypatch, db_session, session_factory)


def _archive(session, project, actor, checkpoint=lambda: None, identity=None):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        writer = ArchiveWriter(archive, checkpoint)
        receipt = export_model_studio(
            session, project.id, identity or project.id, actor, "workspace", writer
        )
    with zipfile.ZipFile(output) as archive:
        content = {name: archive.read(name) for name in archive.namelist()}
    return content, receipt


def _model(session, project, user, name):
    model = ModelAsset(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name=name,
        task_type="video_events",
        input_schema={"full": ["完整 field" * 1000]},
        output_schema={},
        training_spec={},
        release_policy={},
        created_by=user.id,
        updated_by=user.id,
    )
    session.add(model)
    session.flush()
    return model


def test_empty_workspace_has_a_real_virtual_identity(db_session, project, archive_actor):
    content, receipt = _archive(db_session, project, archive_actor)
    assert json.loads(content["workspace/models.json"]) == []
    assert json.loads(content["workspace/workspace.json"])["project_id"] == str(project.id)
    assert receipt["references"] == [{"type": "model_studio", "id": str(project.id)}]
    with pytest.raises(HTTPException) as refused:
        _archive(db_session, project, archive_actor, identity=uuid.uuid4())
    assert refused.value.status_code == 404


def test_all_models_archived_models_and_exact_draft_base_bytes_are_preserved(
    db_session, project, admin_user, admin_client, archive_actor, monkeypatch, tmp_path
):
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    created = create_video_model(admin_client, project)
    model_id = uuid.UUID(created["id"])
    binary = bytes(range(256)) * 8193
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("lodge-model.json", json.dumps(MANIFEST))
        archive.writestr("MODEL_CARD.md", CARD)
        archive.writestr("possessions/__main__.py", "print('full original')\n")
        archive.writestr("weights.bin", binary)
    bundle = buffer.getvalue()
    file_id = upload_file(admin_client, project, "complete.zip", bundle, "application/zip")
    registered = register(admin_client, created["id"], file_id)
    assert registered.status_code == 201, registered.text
    version = db_session.get(ModelVersion, uuid.UUID(registered.json()["id"]))
    assert version is not None
    started = _start(admin_client, created["id"], 0, version_id=str(version.id))
    assert started.status_code == 200, started.text
    complete = "完整 current source\n" * 30000
    edited = _put(admin_client, created["id"], "notes/full.md", complete, 1)
    assert edited.status_code == 200, edited.text
    model = db_session.get(ModelAsset, model_id)
    assert model is not None
    db_session.refresh(model)
    # Retirement prevents new executions, while the original draft base remains audit content.
    version.state = "retired"
    version.retired_at = utcnow()
    db_session.add(version)
    db_session.flush()
    with project_storage_scope(project.tenant_id, project.id):
        storage = get_object_storage()
        source_bytes = storage.get(source_key(model.id, model.source_revision))
        manifest = storage.get(version.manifest_key)
    models = [
        _model(db_session, project, admin_user, f"Authored model {number}") for number in range(105)
    ]
    models[80].archived_at = utcnow()
    db_session.add(models[80])
    db_session.flush()
    expected = {str(item.id) for item in models} | {str(model.id)}

    content, receipt = _archive(db_session, project, archive_actor)

    index = json.loads(content["workspace/models.json"])
    assert {entry["id"] for entry in index} == expected
    assert {reference["id"] for reference in receipt["references"]} == expected | {str(project.id)}
    path = f"workspace/models/{model.id}"
    assert content[path + "/source.json"] == source_bytes
    assert json.loads(content[path + "/source.json"])["files"]["notes/full.md"] == complete
    assert content[path + "/source-base-bundle"] == bundle
    assert content[path + "/source-base-manifest.json"] == manifest
    assert json.loads(content[path + "/source-base.json"])["state"] == "retired"
    assert json.loads(content[f"workspace/models/{models[80].id}/model.json"])["archived_at"]
    assert (
        json.loads(content[f"workspace/models/{models[90].id}/model.json"])["input_schema"]
        == models[90].input_schema
    )


def test_workspace_obeys_selected_branch_and_cooperative_cancellation(
    db_session, project, admin_user, archive_actor
):
    main = _model(db_session, project, admin_user, "Main authored source")
    branch = ProjectBranch(
        project_id=project.id, tenant_id=project.tenant_id, name="Model archive", clock_at=utcnow()
    )
    db_session.add(branch)
    db_session.flush()
    with project_branch_scope(branch.id):
        selected = _model(db_session, project, admin_user, "Branch authored source")
        content, _ = _archive(db_session, project, archive_actor)
    assert [item["id"] for item in json.loads(content["workspace/models.json"])] == [
        str(selected.id)
    ]
    content, _ = _archive(db_session, project, archive_actor)
    assert [item["id"] for item in json.loads(content["workspace/models.json"])] == [str(main.id)]

    class Cancelled(Exception):
        pass

    checks = 0

    def cancel():
        nonlocal checks
        checks += 1
        if checks == 4:
            raise Cancelled

    with pytest.raises(Cancelled):
        _archive(db_session, project, archive_actor, cancel)
    assert checks == 4


def test_changed_or_corrupt_model_source_refuses_publication(
    db_session, project, admin_user, admin_client, archive_actor, monkeypatch, tmp_path
):
    monkeypatch.setattr(settings, "object_storage_local_root", str(tmp_path))
    created = create_video_model(admin_client, project)
    started = _start(admin_client, created["id"], 0, template=True)
    assert started.status_code == 200, started.text
    model = db_session.get(ModelAsset, uuid.UUID(created["id"]))
    assert model is not None
    db_session.refresh(model)
    changed = False

    def change():
        nonlocal changed
        if not changed and db_session.is_modified(model) is False:
            changed = True
            model.config_version += 1
            db_session.add(model)
            db_session.flush()

    # Change after its original metadata was serialized, while source bytes stream.
    original_blob = ArchiveWriter.blob

    def blob(writer, *args, **kwargs):
        change()
        return original_blob(writer, *args, **kwargs)

    with monkeypatch.context() as patch:
        patch.setattr(ArchiveWriter, "blob", blob)
        with pytest.raises(HTTPException) as refused:
            _archive(db_session, project, archive_actor)
    assert changed and refused.value.status_code == 409

    with project_storage_scope(project.tenant_id, project.id):
        get_object_storage().put(
            source_key(model.id, model.source_revision), b"private corrupt bytes"
        )
    with pytest.raises(HTTPException) as corrupt:
        _archive(db_session, project, archive_actor)
    assert corrupt.value.status_code == 409
    assert "private corrupt" not in str(corrupt.value.detail)


@pytest.mark.parametrize("change", ["insert", "remove", "branch_move"])
def test_complete_portfolio_rejects_a_midstream_source_set_change(
    db_session, project, admin_user, archive_actor, monkeypatch, change
):
    model = _model(db_session, project, admin_user, "Original portfolio member")
    branch = ProjectBranch(
        project_id=project.id, tenant_id=project.tenant_id, name="Moved model", clock_at=utcnow()
    )
    db_session.add(branch)
    db_session.commit()
    model_id, branch_id = model.id, branch.id
    original_rows = ArchiveWriter.rows
    changed = False

    def rows(writer, path, values, *, array=True):
        nonlocal changed
        original_rows(writer, path, values, array=array)
        if path.endswith("/models.json"):
            if change == "insert":
                _model(db_session, project, admin_user, "New portfolio member")
            elif change == "remove":
                db_session.delete(model)
                db_session.flush()
            else:
                # A schema-owner migration can relocate an existing source;
                # only this fixture write is privileged, never the archive read.
                with Session(db_session.get_bind()) as migration:
                    with schema_owner(migration):
                        result = migration.execute(
                            text("UPDATE model_assets SET project_branch_id=:branch WHERE id=:id"),
                            {"branch": branch_id, "id": model_id},
                        )
                        assert result.rowcount == 1
                    migration.commit()
            changed = True

    monkeypatch.setattr(ArchiveWriter, "rows", rows)
    with pytest.raises(HTTPException) as refused:
        _archive(db_session, project, archive_actor)
    assert changed
    assert refused.value.status_code in (403, 404, 409)
