"""A slow Blob write must not hold a database transaction open."""

import time
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.assets.folders import AssetFolderPlacement
from backend.models.file_asset import FileAsset
from backend.models.file_upload_sessions import FileUploadSession
from backend.modules.object_storage import get_object_storage
from backend.modules.permissions.members import add_member
from backend.tests.api.apps.test_file_upload_finalization import staged, url
from backend.tests.support.database_roles import owner_role
from backend.tests.support.file_upload_worker import exhaust_retries
from backend.tests.support.file_upload_worker import worker as worker  # noqa: F401
from backend.tests.support.http_fixtures import _token_for
from backend.workers.documents import file_upload

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("destination", ["shared", "personal", "personal_explicit"])
def test_deferred_creation_keeps_destination_through_commit(
    destination, admin_client, project, worker, db_session, admin_user, normal_user, monkeypatch
):
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    db_session.commit()
    if destination == "shared":
        response = admin_client.post(
            f"/api/projects/{project.id}/library/folders", json={"name": "Game videos"}
        )
        assert response.status_code == 201, response.text
    else:
        response = admin_client.get(f"/api/projects/{project.id}/library/my-files")
        assert response.status_code == 200, response.text
    folder_id = response.json()["id"]
    identifier = staged(admin_client, project)
    headers = {"X-Lodge-Library-Folder": folder_id} if destination != "personal" else {}
    assert (
        admin_client.post(url(project, identifier) + "/finalize", headers=headers).status_code
        == 202
    )
    db_session.expire_all()
    queued = db_session.get(FileUploadSession, uuid.UUID(identifier))
    assert queued.finalization_context["destination"] == (
        {"folder_id": folder_id, "owner_id": None}
        if destination != "personal"
        else {"folder_id": None, "owner_id": str(admin_user.id)}
    )
    create = file_upload.create_verified_stream_file_asset

    def create_with_deferred_commit(session, **kwargs):
        file = create(session, **kwargs)
        commit = session.commit

        def commit_with_constraints():
            # The test session commits a savepoint; force Postgres's deferred
            # placement trigger at the real commit boundary being exercised.
            session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            commit()

        monkeypatch.setattr(session, "commit", commit_with_constraints)
        return file

    monkeypatch.setattr(
        file_upload, "create_verified_stream_file_asset", create_with_deferred_commit
    )
    # Production executes this job as system work, with no person principal.
    with tenant_scope(project.tenant_id), principal_scope(None), owner_role(db_session):
        assert file_upload.execute_upload(uuid.UUID(identifier)) is False
    db_session.expire_all()
    row = db_session.get(FileUploadSession, uuid.UUID(identifier))
    assert row.status == "completed"
    with owner_role(db_session):
        placement = db_session.get(AssetFolderPlacement, (project.id, "file", row.file_id))
        assert placement is not None and str(placement.folder_id) == folder_id
    admin_client.headers["Authorization"] = f"Bearer {_token_for(normal_user)}"
    read = admin_client.get(f"/api/projects/{project.id}/files/{row.file_id}")
    assert read.status_code == (200 if destination == "shared" else 404), read.text


def test_slow_blob_write_releases_database_transaction(
    admin_client, project, worker, db_session, monkeypatch
):
    identifier = staged(admin_client, project)
    assert admin_client.post(url(project, identifier) + "/finalize").status_code == 202
    storage = get_object_storage()
    put = storage.put
    create = file_upload.create_verified_stream_file_asset
    observed = []

    def create_with_short_idle_timeout(session, **kwargs):
        session.execute(text("SET LOCAL idle_in_transaction_session_timeout = '500ms'"))

        def slow_put(*args, **put_kwargs):
            observed.append(session.in_transaction())
            time.sleep(1.2)
            return put(*args, **put_kwargs)

        monkeypatch.setattr(storage, "put", slow_put)
        return create(session, **kwargs)

    monkeypatch.setattr(
        file_upload, "create_verified_stream_file_asset", create_with_short_idle_timeout
    )
    assert file_upload.execute_upload(uuid.UUID(identifier)) is False
    assert observed == [False]
    db_session.expire_all()
    row = db_session.get(FileUploadSession, uuid.UUID(identifier))
    assert row.status == "completed"
    assert db_session.get(FileAsset, row.file_id) is not None


def test_database_failure_after_blob_write_removes_blob(
    admin_client, project, worker, db_session, monkeypatch
):
    identifier = staged(admin_client, project)
    assert admin_client.post(url(project, identifier) + "/finalize").status_code == 202
    storage = get_object_storage()
    put = storage.put
    create = file_upload.create_verified_stream_file_asset
    written = []

    def record_put(key, *args, **kwargs):
        result = put(key, *args, **kwargs)
        written.append(key)
        return result

    def create_with_failed_registration(session, **kwargs):
        def fail_flush(*args, **flush_kwargs):
            raise OperationalError("registration", {}, Exception("connection lost"))

        monkeypatch.setattr(session, "flush", fail_flush)
        return create(session, **kwargs)

    monkeypatch.setattr(storage, "put", record_put)
    monkeypatch.setattr(
        file_upload, "create_verified_stream_file_asset", create_with_failed_registration
    )
    exhaust_retries(identifier, OperationalError)
    assert len(written) == file_upload.KIND.max_attempts
    assert all(not storage.exists(key) for key in written)
    db_session.expire_all()
    row = db_session.get(FileUploadSession, uuid.UUID(identifier))
    assert row.status == "failed" and row.file_id is None


def test_revoked_uploader_cannot_commit_after_streaming(
    admin_client, project, worker, db_session, admin_user, monkeypatch
):
    identifier = staged(admin_client, project)
    assert admin_client.post(url(project, identifier) + "/finalize").status_code == 202
    storage = get_object_storage()
    put = storage.put
    written = []
    user_id = admin_user.id

    def revoke_after_put(key, *args, **kwargs):
        result = put(key, *args, **kwargs)
        written.append(key)
        user = db_session.get(User, user_id)
        user.is_active = False
        db_session.add(user)
        db_session.commit()
        return result

    monkeypatch.setattr(storage, "put", revoke_after_put)
    with pytest.raises(PermissionError, match="no longer has access"):
        file_upload.execute_upload(uuid.UUID(identifier))
    assert written and all(not storage.exists(key) for key in written)
    db_session.expire_all()
    row = db_session.get(FileUploadSession, uuid.UUID(identifier))
    assert row.status == "failed" and row.file_id is None


def test_cancel_during_blob_write_fences_publication(
    admin_client, project, worker, db_session, monkeypatch
):
    identifier = staged(admin_client, project)
    assert admin_client.post(url(project, identifier) + "/finalize").status_code == 202
    storage = get_object_storage()
    put = storage.put
    written = []

    def cancel_after_put(key, *args, **kwargs):
        result = put(key, *args, **kwargs)
        written.append(key)
        assert admin_client.delete(url(project, identifier)).status_code == 204
        return result

    monkeypatch.setattr(storage, "put", cancel_after_put)
    assert file_upload.execute_upload(uuid.UUID(identifier)) is False
    assert written and all(not storage.exists(key) for key in written)
    db_session.expire_all()
    row = db_session.get(FileUploadSession, uuid.UUID(identifier))
    assert row.status == "aborted" and row.file_id is None


@pytest.mark.parametrize("did_commit", [False, True])
def test_connection_loss_during_commit_preserves_only_published_blob(
    did_commit, admin_client, project, worker, db_session, monkeypatch
):
    identifier = staged(admin_client, project)
    assert admin_client.post(url(project, identifier) + "/finalize").status_code == 202
    storage = get_object_storage()
    put = storage.put
    create = file_upload.create_verified_stream_file_asset
    written = []

    def record_put(key, *args, **kwargs):
        result = put(key, *args, **kwargs)
        written.append(key)
        return result

    def ambiguous_commit(session, **kwargs):
        file = create(session, **kwargs)
        commit = session.commit

        def lose_connection():
            if did_commit:
                commit()
            raise OperationalError("commit", {}, Exception("connection lost"))

        monkeypatch.setattr(session, "commit", lose_connection)
        return file

    monkeypatch.setattr(storage, "put", record_put)
    monkeypatch.setattr(file_upload, "create_verified_stream_file_asset", ambiguous_commit)
    if did_commit:
        assert file_upload.execute_upload(uuid.UUID(identifier)) is False
    else:
        exhaust_retries(identifier, OperationalError)
    assert len(written) == (1 if did_commit else file_upload.KIND.max_attempts)
    assert all(storage.exists(key) is did_commit for key in written)
    db_session.expire_all()
    row = db_session.get(FileUploadSession, uuid.UUID(identifier))
    assert row.status == ("completed" if did_commit else "failed")
    assert (row.file_id is not None) is did_commit


def test_unavailable_commit_receipt_does_not_delete_possible_committed_blob(
    admin_client, project, worker, db_session, monkeypatch
):
    identifier = staged(admin_client, project)
    assert admin_client.post(url(project, identifier) + "/finalize").status_code == 202
    storage = get_object_storage()
    put = storage.put
    create = file_upload.create_verified_stream_file_asset
    written = []

    def record_put(key, *args, **kwargs):
        result = put(key, *args, **kwargs)
        written.append(key)
        return result

    def commit_then_disconnect(session, **kwargs):
        file = create(session, **kwargs)
        commit = session.commit

        def lose_connection():
            commit()
            raise OperationalError("commit", {}, Exception("connection lost"))

        monkeypatch.setattr(session, "commit", lose_connection)
        return file

    def unavailable(*args):
        raise OperationalError("receipt", {}, Exception("database unavailable"))

    monkeypatch.setattr(storage, "put", record_put)
    monkeypatch.setattr(file_upload, "create_verified_stream_file_asset", commit_then_disconnect)
    monkeypatch.setattr(file_upload, "_file_commit_visible", unavailable)
    # The retry finds the run already completed, so the worker stops quietly.
    assert file_upload.execute_upload(uuid.UUID(identifier)) is False
    assert len(written) == 1 and storage.exists(written[0])
    db_session.expire_all()
    row = db_session.get(FileUploadSession, uuid.UUID(identifier))
    assert row.status == "completed" and row.file_id is not None
