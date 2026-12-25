"""Actual worker archives disclose complete source bytes only under live authority."""

from __future__ import annotations

import asyncio
import io
import json
import os
import uuid
from datetime import timedelta

import pytest
from fastapi import HTTPException, Request
from sqlmodel import Session

from backend.api.library import downloads
from backend.core.auth.base import AuthUser
from backend.core.db import session as db_sessions
from backend.core.middleware.library_context import library_folder_scope
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.assets.library_transfers import LibraryTransfer
from backend.models.base import utcnow
from backend.models.file_asset import FileAsset
from backend.models.workspaces.app import AppWorkspace
from backend.modules.library import operations
from backend.modules.library.transfers import archive_io, archive_run
from backend.modules.library.transfers.control import TransferControl, ledger_session
from backend.modules.library.transfers.download import library_download_or_404
from backend.modules.library.transfers.download_tokens import issue_library_download_url
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.read_bindings import capture_viewer_binding
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.workers import access_context, runtime
from backend.workers.library_transfers import recover_library_transfers, run_library_transfer


@pytest.mark.parametrize("interrupt", [None, "cancel", "failed_upload", "cleanup_retry", "recover"])
def test_actual_worker_zip_manifest_download_and_cancellation(
    monkeypatch, tmp_path, engine, owner_engine, access_fixture, interrupt
):
    import zipfile

    f = access_fixture
    storage = LocalFilesystemBackend(tmp_path)
    original = bytes(range(256)) * 10000
    storage.put("source/complete.bin", original)
    for module in (archive_io, archive_run, downloads):
        monkeypatch.setattr(module, "get_object_storage", lambda: storage)

    async def admitted(request):
        return None

    monkeypatch.setattr(downloads, "admit_request", admitted)
    monkeypatch.setattr(db_sessions, "_session_factory", lambda: Session(engine))
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    monkeypatch.setattr(runtime, "get_session", lambda: Session(owner_engine))
    user = AuthUser(
        user_id=f.principal.principal_id,
        email="reader@example.test",
        display_name="Reader",
        tenant_id=f.tenant,
    )
    job_id = uuid.uuid4()
    with tenant_scope(f.tenant), principal_scope(f.principal):
        binding = capture_viewer_binding(user)
        with Session(owner_engine) as session:
            root = operations.project_root(session, f.project)
            folder = operations.create_folder(session, f.project, root, "Originals : / 文")
            file = FileAsset(
                project_id=f.project,
                tenant_id=f.tenant,
                name="Original binary",
                filename="complete.bin",
                blob_key="source/complete.bin",
                size_bytes=len(original),
            )
            app = AppWorkspace(
                project_id=f.project,
                tenant_id=f.tenant,
                name="Complete app",
                source_files={"src/full.ts": "const x = '" + "全文" * 5000 + "';"},
            )
            with library_folder_scope(folder):
                session.add_all([file, app])
                session.flush()
                file_id, app_id = file.id, app.id
                session.commit()
            session.add(
                LibraryTransfer(
                    id=job_id,
                    project_id=f.project,
                    tenant_id=f.tenant,
                    principal_kind="user",
                    principal_id=user.user_id,
                    request={
                        "operation": "download",
                        "items": [{"type": "folder", "id": str(folder)}],
                        "binding": binding,
                    },
                    created_at=utcnow(),
                    updated_at=utcnow(),
                )
            )
            session.commit()
    if interrupt in ("cancel", "failed_upload", "cleanup_retry"):
        put = storage.put
        delete = storage.delete
        cleanup_failed = False

        def failed_cleanup(key):
            nonlocal cleanup_failed
            if interrupt == "cleanup_retry" and not cleanup_failed:
                cleanup_failed = True
                raise IOError("Temporary cleanup outage")
            delete(key)

        monkeypatch.setattr(storage, "delete", failed_cleanup)

        def interrupted_upload(key, data, **kwargs):
            result = put(key, data, **kwargs)
            if key.startswith(archive_run.archive_prefix(job_id)):
                if interrupt in ("failed_upload", "cleanup_retry"):
                    raise IOError("Private provider failure containing no public-safe detail")
                with ledger_session() as session:
                    job = session.get(LibraryTransfer, job_id)
                    job.cancel_requested = True
                    session.add(job)
                    session.commit()
            return result

        monkeypatch.setattr(storage, "put", interrupted_upload)
    with principal_scope(None), access_context.scheduler_access_scope():
        if interrupt == "recover":

            class WorkerCrash(BaseException):
                pass

            record_export = TransferControl.record_export

            def crashed_export(control, ordinal, evidence):
                record_export(control, ordinal, evidence)
                raise WorkerCrash()

            monkeypatch.setattr(TransferControl, "record_export", crashed_export)
            with pytest.raises(WorkerCrash):
                run_library_transfer.fn(str(job_id))
            monkeypatch.setattr(TransferControl, "record_export", record_export)
            with ledger_session() as session:
                job = session.get(LibraryTransfer, job_id)
                assert job.state == "running" and job.completed == 1 and job.plan_ready
                job.lease_until = utcnow() - timedelta(seconds=1)
                session.add(job)
                session.commit()
            dispatched = []
            monkeypatch.setattr(
                run_library_transfer,
                "send_with_options",
                lambda **options: dispatched.append(options),
            )
            with ledger_session() as session:
                recover_library_transfers(session)
            assert {"args": (str(job_id),), "tenant_id": str(f.tenant)} in dispatched
        run_library_transfer.fn(str(job_id))
        run_library_transfer.fn(str(job_id))
        with ledger_session() as session:
            job = session.get(LibraryTransfer, job_id)
            if interrupt in ("cancel", "failed_upload", "cleanup_retry"):
                assert job.state == ("cancelled" if interrupt == "cancel" else "failed")
                assert job.archive_key is None
                assert set(storage.list()) == {"source/complete.bin"}
                assert not job.error or "Private provider" not in job.error
                return
            assert job.state == "succeeded" and job.completed == job.total == 3
            key = job.archive_key
    with zipfile.ZipFile(io.BytesIO(storage.get(key))) as archive:
        manifest = json.loads(archive.read("manifest.json"))
        entries = {entry["id"]: entry for entry in manifest["items"]}
        binary_path = next(
            member["path"]
            for member in entries[str(file_id)]["files"]
            if member["path"].endswith("complete.bin")
        )
        assert archive.read(binary_path) == original
        app_path = entries[str(app_id)]["files"][0]["path"]
        assert (
            json.loads(archive.read(app_path))["source_files"]["src/full.ts"]
            == "const x = '" + "全文" * 5000 + "';"
        )
        assert entries[str(folder)]["name"] == "Originals : / 文"
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert library_download_or_404(session, job_id, user, key).key == key
        token = issue_library_download_url(job_id, user, key).rsplit("/", 1)[-1]
    request = Request(
        {"type": "http", "method": "GET", "path": "/api/library-downloads/" + token, "headers": []}
    )
    response = asyncio.run(downloads.redeem_archive(token, request))
    assert response.media_type == "application/zip"
    asyncio.run(response.background())
    with Session(owner_engine) as session:
        account = session.get(User, uuid.UUID(user.user_id))
        account.is_active = False
        session.add(account)
        session.commit()
    with pytest.raises(HTTPException) as suspended:
        asyncio.run(downloads.redeem_archive(token, request))
    assert suspended.value.status_code == 404
    with Session(owner_engine) as session:
        account = session.get(User, uuid.UUID(user.user_id))
        account.is_active = True
        session.add(account)
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        with pytest.raises(HTTPException):
            library_download_or_404(session, job_id, user, key + "wrong")
    # A newly restricted original invalidates even an already issued capability.
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        operations.set_folder_access(
            session,
            f.project,
            folder,
            scopes=[{"dimension_id": str(f.dimension), "acceptable_keys": [str(f.first)]}],
            markings=[],
        )
        session.commit()
    with pytest.raises(HTTPException) as denied:
        asyncio.run(downloads.redeem_archive(token, request))
    assert denied.value.status_code == 404
