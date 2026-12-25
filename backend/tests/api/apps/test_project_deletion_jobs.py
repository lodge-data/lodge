"""Project deletion request, cancellation and resumable cleanup boundaries."""

import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.file_upload_sessions import FileUploadSession
from backend.models.operations.project_deletions import ProjectDeletion
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("branch_scoped", [False, True])
def test_delete_refuses_until_connector_transfer_cleanup(
    admin_client, project, admin_user, db_session, deletion_worker, branch_scoped
):
    from backend.core.ontology.branch_scope import selected_branch_scope

    worker, _sent, removed = deletion_worker
    branch_id = None
    if branch_scoped:
        branch = ProjectBranch(
            project_id=project.id,
            tenant_id=project.tenant_id,
            name="transfer branch",
            created_by=admin_user.id,
        )
        db_session.add(branch)
        db_session.commit()
        branch_id = branch.id
    with selected_branch_scope(branch_id):
        owner = FileUploadSession(
            project_id=project.id,
            tenant_id=project.tenant_id,
            project_branch_id=branch_id,
            filename="game.mov",
            size_bytes=8,
            chunk_bytes=8,
            expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
            finalization_context={
                "connector_staging_key": f"files/{project.id}/{uuid.uuid4()}.bin"
            },
        )
        db_session.add(owner)
        db_session.commit()
    project_id = project.id
    job = admin_client.delete(f"/api/projects/{project_id}").json()
    worker.run_project_deletion.fn(job["id"])
    db_session.expire_all()
    result = db_session.get(ProjectDeletion, uuid.UUID(job["id"]))
    assert result.status == "failed"
    assert "transfer or its cleanup is still in progress" in result.error_text
    assert db_session.get(Project, project_id) is not None
    assert removed == []


def test_database_rejects_cross_tenant_deletion_writes(
    admin_client, project, db_session, deletion_worker
):
    from sqlalchemy import delete, update
    from sqlalchemy.exc import ProgrammingError

    from backend.core.middleware.tenant_context import tenant_scope

    response = admin_client.delete(f"/api/projects/{project.id}")
    assert response.status_code == 202, response.text
    identifier = uuid.UUID(response.json()["id"])
    row = db_session.get(ProjectDeletion, identifier)
    duplicate = ProjectDeletion(
        **{**row.model_dump(), "id": uuid.uuid4(), "target_project_id": uuid.uuid4()}
    )
    db_session.commit()
    with tenant_scope(uuid.uuid4()):
        for statement in (
            update(ProjectDeletion).values(phase="foreign write"),
            delete(ProjectDeletion),
        ):
            assert (
                db_session.execute(statement.where(ProjectDeletion.id == identifier)).rowcount == 0
            )
        with pytest.raises(ProgrammingError, match="row-level security"):
            db_session.add(duplicate)
            db_session.flush()
        db_session.rollback()
    with tenant_scope(project.tenant_id):
        assert db_session.get(ProjectDeletion, identifier) is not None


@pytest.fixture
def deletion_worker(monkeypatch, session_factory):
    from backend.workers.operations import project_deletions as worker

    sent = []
    removed = []
    monkeypatch.setattr(worker.run_project_deletion, "send", lambda job_id: sent.append(job_id))
    monkeypatch.setattr(worker.runtime, "get_session", session_factory)
    monkeypatch.setattr(
        "backend.modules.object_storage.factory.get_object_storage",
        lambda: SimpleNamespace(delete=lambda key: removed.append(key)),
    )
    return worker, sent, removed


def test_delete_enqueues_once_without_removing_project(
    admin_client: TestClient, project: Project, db_session: Session, deletion_worker
):
    worker, sent, removed = deletion_worker
    response = admin_client.delete(f"/api/projects/{project.id}")
    assert response.status_code == 202, response.text
    job = response.json()
    assert job["status"] == "queued"
    assert db_session.get(Project, project.id) is not None
    duplicate = admin_client.delete(f"/api/projects/{project.id}")
    assert duplicate.status_code == 202
    assert duplicate.json()["id"] == job["id"]
    assert sent == [job["id"]]
    assert not removed


def test_queued_cancellation_preserves_project(admin_client, project, db_session, deletion_worker):
    worker, sent, removed = deletion_worker
    job = admin_client.delete(f"/api/projects/{project.id}").json()
    response = admin_client.post(f"/api/projects/deletions/{job['id']}/cancel")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "cancelled"
    worker.run_project_deletion.fn(job["id"])
    assert db_session.get(Project, project.id) is not None
    assert not removed


def test_worker_removes_records_then_cleans_storage(
    admin_client, project, db_session, deletion_worker
):
    worker, sent, removed = deletion_worker
    from backend.models.file_asset import FileAsset

    asset = FileAsset(
        name="evidence",
        filename="evidence.txt",
        blob_key="delete-test/evidence",
        project_id=project.id,
    )
    db_session.add(asset)
    db_session.commit()
    project_id = project.id
    job = admin_client.delete(f"/api/projects/{project_id}").json()
    worker.run_project_deletion.fn(job["id"])
    db_session.expire_all()
    assert db_session.get(Project, project_id) is None
    assert removed == ["delete-test/evidence"]
    response = admin_client.get(f"/api/projects/deletions/{job['id']}")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "succeeded"
    assert response.json()["records_deleted"] is True
    worker.run_project_deletion.fn(job["id"])
    assert removed == ["delete-test/evidence"]


def test_worker_cleans_video_storyboard_blobs(admin_client, project, db_session, deletion_worker):
    worker, sent, removed = deletion_worker
    from backend.models.file_asset import FileAsset
    from backend.models.video_storyboards import VideoStoryboard

    asset = FileAsset(
        name="film", filename="film.mov", blob_key="delete-test/film", project_id=project.id
    )
    db_session.add(asset)
    db_session.flush()
    for source, status, blob in (
        ("delete-test/film", "ready", "delete-test/film.storyboard.bin"),
        ("delete-test/film-earlier", "pending", None),
    ):
        db_session.add(
            VideoStoryboard(
                tenant_id=project.tenant_id,
                project_id=project.id,
                file_id=asset.id,
                source_key=source,
                status=status,
                blob_key=blob,
                manifest={} if blob else None,
            )
        )
    db_session.commit()
    job = admin_client.delete(f"/api/projects/{project.id}").json()
    worker.run_project_deletion.fn(job["id"])
    assert sorted(removed) == ["delete-test/film", "delete-test/film.storyboard.bin"]


def test_failed_cleanup_retains_manifest_and_retry(
    admin_client, project, db_session, deletion_worker, monkeypatch
):
    worker, sent, removed = deletion_worker
    from backend.models.file_asset import FileAsset

    db_session.add(
        FileAsset(
            name="evidence",
            filename="evidence.txt",
            blob_key="delete-test/retry",
            project_id=project.id,
        )
    )
    db_session.commit()
    job = admin_client.delete(f"/api/projects/{project.id}").json()

    def unavailable():
        raise OSError("storage unavailable")

    monkeypatch.setattr("backend.modules.object_storage.factory.get_object_storage", unavailable)
    worker.run_project_deletion.fn(job["id"])
    row = db_session.get(ProjectDeletion, uuid.UUID(job["id"]))
    assert row.status == "failed"
    assert row.records_deleted is True
    assert row.storage_manifest["keys"] == ["delete-test/retry"]
    retry = admin_client.post(f"/api/projects/deletions/{job['id']}/retry")
    assert retry.status_code == 202, retry.text
    monkeypatch.setattr(
        "backend.modules.object_storage.factory.get_object_storage",
        lambda: SimpleNamespace(delete=lambda key: removed.append(key)),
    )
    worker.run_project_deletion.fn(job["id"])
    db_session.refresh(row)
    assert row.status == "succeeded"
    assert removed == ["delete-test/retry"]


def test_unknown_deletion_is_not_disclosed(admin_client):
    unknown = uuid.uuid4()
    assert admin_client.get(f"/api/projects/deletions/{unknown}").status_code == 404
    assert admin_client.post(f"/api/projects/deletions/{unknown}/cancel").status_code == 404
    assert admin_client.post(f"/api/projects/deletions/{unknown}/retry").status_code == 404


def test_other_user_cannot_delete_or_control_job(
    admin_client, normal_user, project, deletion_worker
):
    from backend.tests.conftest import _token_for

    job = admin_client.delete(f"/api/projects/{project.id}").json()
    admin_client.headers.update({"Authorization": f"Bearer {_token_for(normal_user)}"})
    response = admin_client.delete(f"/api/projects/{project.id}")
    assert response.status_code == 404, response.text
    for method, suffix in (("get", ""), ("post", "/cancel"), ("post", "/retry")):
        response = getattr(admin_client, method)(f"/api/projects/deletions/{job['id']}{suffix}")
        assert response.status_code == 404, response.text


def test_cancel_during_cleanup_preserves_manifest_for_retry(
    admin_client, project, db_session, deletion_worker, monkeypatch
):
    worker, sent, removed = deletion_worker
    from backend.models.file_asset import FileAsset

    for index in range(2):
        db_session.add(
            FileAsset(
                name=f"file {index}",
                filename=f"{index}.txt",
                blob_key=f"delete-test/cancel/{index}",
                project_id=project.id,
            )
        )
    db_session.commit()
    job = admin_client.delete(f"/api/projects/{project.id}").json()

    def remove_and_stop(key):
        removed.append(key)
        result = admin_client.post(f"/api/projects/deletions/{job['id']}/cancel")
        assert result.status_code == 200, result.text

    monkeypatch.setattr(
        "backend.modules.object_storage.factory.get_object_storage",
        lambda: SimpleNamespace(delete=remove_and_stop),
    )
    worker.run_project_deletion.fn(job["id"])
    row = db_session.get(ProjectDeletion, uuid.UUID(job["id"]))
    assert row.status == "cancelled"
    assert row.records_deleted is True
    assert len(row.storage_manifest["keys"]) == 2
    assert len(removed) == 1
    result = admin_client.post(f"/api/projects/deletions/{job['id']}/retry")
    assert result.status_code == 202, result.text
    monkeypatch.setattr(
        "backend.modules.object_storage.factory.get_object_storage",
        lambda: SimpleNamespace(delete=lambda key: removed.append(key)),
    )
    worker.run_project_deletion.fn(job["id"])
    db_session.refresh(row)
    assert row.status == "succeeded"
    assert set(removed) == {"delete-test/cancel/0", "delete-test/cancel/1"}


@pytest.mark.parametrize("restriction", ["tenant", "project_key"])
def test_retained_job_keeps_tenant_and_key_confinement(
    admin_client, admin_user, project, deletion_worker, app, monkeypatch, restriction
):
    from backend.api.auth import get_current_user
    from backend.core.auth.base import AuthUser

    worker, _, _ = deletion_worker
    job = admin_client.delete(f"/api/projects/{project.id}").json()
    worker.run_project_deletion.fn(job["id"])
    identity = AuthUser(
        user_id=str(admin_user.id),
        email=admin_user.email,
        display_name=admin_user.display_name,
        is_admin=True,
        tenant_id=uuid.uuid4() if restriction == "tenant" else admin_user.tenant_id,
        granted_project_ids=[uuid.uuid4()] if restriction == "project_key" else None,
    )
    monkeypatch.setitem(app.dependency_overrides, get_current_user, lambda: identity)
    for method, suffix in (("get", ""), ("post", "/cancel"), ("post", "/retry")):
        response = getattr(admin_client, method)(f"/api/projects/deletions/{job['id']}{suffix}")
        assert response.status_code == 404, response.text


def test_worker_removes_native_table_in_project_transaction(
    admin_client, project, db_session, deletion_worker
):
    from sqlalchemy import text

    from backend.core.db.owner_operations import create_asset_table
    from backend.models.tables.data_tables import DataTable

    worker, _, _ = deletion_worker
    name = f"data_{project.id.hex[:8]}_delete_job"
    create_asset_table(db_session, name, [("id", "BIGINT")])
    db_session.add(
        DataTable(
            project_id=project.id,
            display_name="Native table",
            pg_table_name=name,
            columns=[{"name": "id", "type": "BIGINT"}],
        )
    )
    db_session.commit()
    job = admin_client.delete(f"/api/projects/{project.id}").json()
    worker.run_project_deletion.fn(job["id"])
    assert (
        db_session.execute(text("SELECT to_regclass(:name)"), {"name": name}).scalar_one() is None
    )
    status = admin_client.get(f"/api/projects/deletions/{job['id']}")
    assert status.json()["status"] == "succeeded", status.text


def test_cancel_never_interrupts_a_reused_unrelated_database_connection(
    admin_client, project, db_session, deletion_worker
):
    from sqlalchemy import text

    job = admin_client.delete(f"/api/projects/{project.id}").json()
    row = db_session.get(ProjectDeletion, uuid.UUID(job["id"]))
    row.status = "running"
    row.database_pid = db_session.execute(text("SELECT pg_backend_pid()")).scalar_one()
    db_session.add(row)
    db_session.commit()
    result = admin_client.post(f"/api/projects/deletions/{job['id']}/cancel")
    assert result.status_code == 200, result.text
    assert result.json()["cancel_requested"] is True
    assert db_session.execute(text("SELECT 1")).scalar_one() == 1


def test_broker_failure_is_visible_and_keeps_the_project(
    admin_client, project, db_session, deletion_worker, monkeypatch
):
    worker, _, _ = deletion_worker

    def unavailable(job_id):
        raise ConnectionError("broker unavailable")

    monkeypatch.setattr(worker.run_project_deletion, "send", unavailable)
    result = admin_client.delete(f"/api/projects/{project.id}")
    assert result.status_code == 503, result.text
    assert "worker could not be reached" in result.text
    assert db_session.get(Project, project.id) is not None


def test_cleanup_retry_skips_files_already_acknowledged(
    admin_client, project, db_session, deletion_worker, monkeypatch
):
    from backend.models.file_asset import FileAsset

    worker, _, removed = deletion_worker
    for index in range(3):
        db_session.add(
            FileAsset(
                name=f"file {index}",
                filename=f"{index}.txt",
                blob_key=f"delete-test/resume/{index}",
                project_id=project.id,
            )
        )
    db_session.commit()
    job = admin_client.delete(f"/api/projects/{project.id}").json()
    attempted = 0

    def fail_second(key):
        nonlocal attempted
        attempted += 1
        if attempted == 2:
            raise OSError("temporary storage outage")
        removed.append(key)

    monkeypatch.setattr(
        "backend.modules.object_storage.factory.get_object_storage",
        lambda: SimpleNamespace(delete=fail_second),
    )
    worker.run_project_deletion.fn(job["id"])
    row = db_session.get(ProjectDeletion, uuid.UUID(job["id"]))
    db_session.refresh(row)
    assert row.status == "failed"
    assert row.files_completed == 1
    response = admin_client.post(f"/api/projects/deletions/{job['id']}/retry")
    assert response.status_code == 202, response.text
    monkeypatch.setattr(
        "backend.modules.object_storage.factory.get_object_storage",
        lambda: SimpleNamespace(delete=lambda key: removed.append(key)),
    )
    worker.run_project_deletion.fn(job["id"])
    db_session.refresh(row)
    assert row.status == "succeeded"
    assert len(removed) == len(set(removed)) == 3
    assert row.files_completed == 3
