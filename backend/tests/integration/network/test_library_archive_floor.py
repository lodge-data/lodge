"""Even an empty folder archive retains its originally disclosed restrictions."""

import os
import uuid

import pytest
from fastapi import HTTPException
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.db import session as db_sessions
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.assets.folders import AssetFolder
from backend.models.assets.library_transfers import LibraryTransfer
from backend.models.base import utcnow
from backend.modules.library import operations
from backend.modules.library.transfers import archive_run
from backend.modules.library.transfers.control import ledger_session
from backend.modules.library.transfers.download import library_download_or_404
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.read_bindings import capture_viewer_binding
from backend.modules.permissions.data_access.store import replace_principal_grants
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.workers import access_context, runtime
from backend.workers.library_transfers import run_library_transfer


def test_empty_folder_archive_keeps_original_floor_after_source_is_declassified(
    monkeypatch, tmp_path, engine, owner_engine, access_fixture
):
    f = access_fixture
    user = AuthUser(
        user_id=f.principal.principal_id,
        email="reader@example.test",
        display_name="Reader",
        tenant_id=f.tenant,
    )
    storage = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr(archive_run, "get_object_storage", lambda: storage)
    monkeypatch.setattr(db_sessions, "_session_factory", lambda: Session(engine))
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    monkeypatch.setattr(runtime, "get_session", lambda: Session(owner_engine))
    job_id, grant_id = uuid.uuid4(), uuid.uuid4()
    with tenant_scope(f.tenant), principal_scope(f.principal):
        binding = capture_viewer_binding(user)
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        root = operations.project_root(session, f.project)
        folder = operations.create_folder(session, f.project, root, "Restricted empty folder")
        operations.set_folder_access(
            session,
            f.project,
            folder,
            scopes=[{"dimension_id": str(f.dimension), "acceptable_keys": [str(f.first)]}],
            markings=[],
        )
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=grant_id,
            key_ids=[f.first],
        )
        session.add(
            LibraryTransfer(
                id=job_id,
                project_id=f.project,
                tenant_id=f.tenant,
                principal_kind="user",
                principal_id=user.user_id,
                request={
                    "operation": "download",
                    "binding": binding,
                    "items": [{"type": "folder", "id": str(folder)}],
                },
                created_at=utcnow(),
                updated_at=utcnow(),
            )
        )
        session.commit()
    with principal_scope(None), access_context.scheduler_access_scope():
        run_library_transfer.fn(str(job_id))
        with ledger_session() as session:
            job = session.get(LibraryTransfer, job_id)
            assert job.state == "succeeded" and job.completed == 1
            key = job.archive_key
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert library_download_or_404(session, job_id, user, key).key == key
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        operations.set_folder_access(session, f.project, folder, scopes=[], markings=[])
        replace_principal_grants(
            session, f.project, f.principal, source_kind="direct", source_id=grant_id, key_ids=[]
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert session.get(AssetFolder, folder) is not None
        with pytest.raises(HTTPException) as held:
            library_download_or_404(session, job_id, user, key)
        assert held.value.status_code == 404
