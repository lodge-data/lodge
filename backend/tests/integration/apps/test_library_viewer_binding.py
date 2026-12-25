"""Persisted transfer bindings restore current identities on the runtime role."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import get_access_principal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.api_keys import ApiKey
from backend.modules.object_storage import read_bindings
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture


def _actor(owner_engine: Engine, f: AccessFixture) -> AuthUser:
    with owner_engine.begin() as connection:
        connection.execute(
            text("UPDATE users SET tenant_id=:tenant WHERE id=CAST(:id AS uuid)"),
            {"tenant": f.tenant, "id": f.principal.principal_id},
        )
    return AuthUser(
        user_id=f.principal.principal_id,
        email="reader@example.test",
        display_name="Reader",
        tenant_id=f.tenant,
    )


def test_binding_restores_the_real_viewer_and_rechecks_active_identity(
    monkeypatch, engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
):
    f = access_fixture
    actor = _actor(owner_engine, f)
    monkeypatch.setattr(read_bindings, "get_session", lambda: Session(engine))
    with tenant_scope(f.tenant), principal_scope(f.principal):
        captured = read_bindings.capture_viewer_binding(actor)
        with pytest.raises(read_bindings.BlobViewerUnavailable):
            read_bindings.capture_viewer_binding(
                actor.model_copy(update={"user_id": str(uuid.uuid4())})
            )
    with principal_scope(None), read_bindings.viewer_binding_scope(captured) as restored:
        assert restored.user_id == actor.user_id
        assert get_access_principal() == f.principal
    with owner_engine.begin() as connection:
        connection.execute(
            text("UPDATE users SET is_active=false WHERE id=CAST(:id AS uuid)"),
            {"id": actor.user_id},
        )
    with principal_scope(None), pytest.raises(read_bindings.BlobViewerUnavailable):
        with read_bindings.viewer_binding_scope(captured):
            pytest.fail("A deactivated identity regained its saved transfer")


def test_binding_intersects_current_key_scope_and_revocation(
    monkeypatch, engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
):
    f = access_fixture
    actor = _actor(owner_engine, f)
    with Session(owner_engine) as owner:
        key = ApiKey(
            name="Transfer key",
            key_prefix="probe",
            key_hash=uuid.uuid4().hex * 2,
            user_id=uuid.UUID(actor.user_id),
            created_by=uuid.UUID(actor.user_id),
            tenant_id=f.tenant,
            scopes=["read:assets", "write:assets"],
            project_ids=[str(f.project)],
        )
        owner.add(key)
        owner.commit()
        key_id = key.id
    monkeypatch.setattr(read_bindings, "get_session", lambda: Session(engine))
    actor = actor.model_copy(
        update={
            "api_key_id": key_id,
            "granted_scopes": ["read:assets", "write:assets"],
            "granted_project_ids": [f.project],
        }
    )
    try:
        with tenant_scope(f.tenant), principal_scope(f.principal):
            captured = read_bindings.capture_viewer_binding(actor)
        with principal_scope(None), read_bindings.viewer_binding_scope(captured) as restored:
            assert restored.api_key_id == key_id
            assert restored.granted_project_ids == [f.project]
        with owner_engine.begin() as connection:
            connection.execute(
                text("UPDATE api_keys SET scopes='[\"read:assets\"]'::jsonb WHERE id=:id"),
                {"id": key_id},
            )
        with principal_scope(None), read_bindings.viewer_binding_scope(captured) as restored:
            assert restored.granted_scopes == ["read:assets"]
        with owner_engine.begin() as connection:
            connection.execute(
                text("UPDATE api_keys SET revoked_at=now() WHERE id=:id"), {"id": key_id}
            )
        with principal_scope(None), pytest.raises(read_bindings.BlobViewerUnavailable):
            with read_bindings.viewer_binding_scope(captured):
                pytest.fail("A revoked API key regained its saved transfer")
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text("DELETE FROM api_keys WHERE id=:id"), {"id": key_id})


def test_actual_archive_worker_restores_the_recorded_branch_after_recovery_from_main(
    monkeypatch, tmp_path, engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
):
    import io
    import json
    import os
    import zipfile

    from backend.core.db import session as db_sessions
    from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
    from backend.models.assets.library_transfers import LibraryTransfer
    from backend.models.base import utcnow
    from backend.models.project_branches import ProjectBranch
    from backend.models.workspaces.app import AppWorkspace
    from backend.modules.library.transfers import archive_run
    from backend.modules.library.transfers.control import ledger_session
    from backend.modules.object_storage.local import LocalFilesystemBackend
    from backend.workers import access_context, runtime
    from backend.workers.library_transfers import run_library_transfer

    f = access_fixture
    actor = _actor(owner_engine, f)
    storage = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr(archive_run, "get_object_storage", lambda: storage)
    monkeypatch.setattr(db_sessions, "_session_factory", lambda: Session(engine))
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    monkeypatch.setattr(runtime, "get_session", lambda: Session(owner_engine))
    with Session(owner_engine) as owner:
        branch = ProjectBranch(project_id=f.project, tenant_id=f.tenant, name="Recorded checkout")
        owner.add(branch)
        owner.commit()
        branch_id = branch.id
    with tenant_scope(f.tenant), principal_scope(f.principal), selected_branch_scope(branch_id):
        binding = read_bindings.capture_viewer_binding(actor)
        with Session(owner_engine) as owner:
            app = AppWorkspace(
                project_id=f.project,
                tenant_id=f.tenant,
                project_branch_id=branch_id,
                name="Branch-only authored app",
                source_files={"src/main.ts": "export const selected = 'recorded branch';"},
            )
            owner.add(app)
            owner.commit()
            source_id = app.id
            job = LibraryTransfer(
                id=uuid.uuid4(),
                project_id=f.project,
                tenant_id=f.tenant,
                principal_kind="user",
                principal_id=actor.user_id,
                request={
                    "operation": "download",
                    "items": [{"type": "app_workspace", "id": str(source_id)}],
                    "binding": binding,
                },
                created_at=utcnow(),
                updated_at=utcnow(),
            )
            # The ledger is project control-plane state; the saved binding,
            # rather than its row's namespace, selects the content checkout.
            with selected_branch_scope(None):
                owner.add(job)
                owner.commit()
            job_id = job.id
    assert current_project_branch_id() is None
    with principal_scope(None), access_context.scheduler_access_scope():
        run_library_transfer.fn(str(job_id))
        assert current_project_branch_id() is None
        with ledger_session() as session:
            completed = session.get(LibraryTransfer, job_id)
            assert completed is not None and completed.state == "succeeded", completed
            key = completed.archive_key
    assert key is not None
    with zipfile.ZipFile(io.BytesIO(storage.get(key))) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        entry = manifest["items"][0]
        assert entry["id"] == str(source_id)
        content = json.loads(archive.read(entry["files"][0]["path"]))
        assert content["source_files"] == {
            "src/main.ts": "export const selected = 'recorded branch';"
        }
