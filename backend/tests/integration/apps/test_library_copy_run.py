"""Actual worker copy transactions resume without widening content SQL authority."""

from __future__ import annotations

import os
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

from backend.core.auth.base import AuthUser
from backend.core.db import session as db_sessions
from backend.core.middleware.library_context import library_folder_scope
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.assets.folders import AssetFolderPlacement
from backend.models.assets.library_transfers import LibraryTransfer, LibraryTransferEntry
from backend.models.base import utcnow
from backend.models.file_asset import FileAsset
from backend.models.workspaces.app import AppWorkspace
from backend.modules.library import operations as library
from backend.modules.library.transfers import blob_stream, copy_run
from backend.modules.library.transfers.control import (
    TransferCancelled,
    TransferControl,
    claim,
    ledger_session,
)
from backend.modules.library.transfers.copy_run import run_copy
from backend.modules.library.transfers.plan import build_plan
from backend.modules.object_storage import transaction_writes
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.read_bindings import capture_viewer_binding
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.workers import access_context, runtime


@pytest.mark.parametrize("cancel_file", [False, True])
def test_actual_copy_loop_resumes_results_and_keeps_every_item_in_its_copied_parent(
    monkeypatch,
    tmp_path,
    engine: Engine,
    owner_engine: Engine,
    access_fixture: AccessFixture,
    cancel_file: bool,
):
    f = access_fixture
    job_id = uuid.uuid4()
    user = AuthUser(
        user_id=f.principal.principal_id,
        email="reader@example.test",
        display_name="Reader",
        tenant_id=f.tenant,
    )
    storage = LocalFilesystemBackend(tmp_path)
    payload = b"complete original file\n" * 10000
    storage.put("source/file", payload, content_type="text/plain")
    monkeypatch.setattr(blob_stream, "get_object_storage", lambda: storage)
    monkeypatch.setattr(transaction_writes, "get_object_storage", lambda: storage)
    monkeypatch.setattr(db_sessions, "_session_factory", lambda: Session(engine))
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    monkeypatch.setattr(runtime, "get_session", lambda: Session(owner_engine))
    staged_keys: list[str] = []
    if cancel_file:
        original_clone = copy_run._clone

        def clone_then_cancel(session, project_id, actor, entry, destination, control):
            result = original_clone(session, project_id, actor, entry, destination, control)
            if entry.source_type == "file":
                staged_keys.append(session.get(FileAsset, result[0].id).blob_key)
                with ledger_session() as ledger:
                    job = ledger.get(LibraryTransfer, job_id)
                    job.cancel_requested = True
                    ledger.add(job)
                    ledger.commit()
            return result

        monkeypatch.setattr(copy_run, "_clone", clone_then_cancel)
    with tenant_scope(f.tenant), principal_scope(f.principal):
        binding = capture_viewer_binding(user)
        with Session(owner_engine) as owner:
            owner.execute(
                text("UPDATE users SET tenant_id=:t WHERE id=CAST(:u AS uuid)"),
                {"t": f.tenant, "u": user.user_id},
            )
            root = library.project_root(owner, f.project)
            source_folder = library.create_folder(owner, f.project, root, "Original folder")
            source_app = AppWorkspace(
                project_id=f.project,
                tenant_id=f.tenant,
                name="App",
                source_files={"src/main.ts": "export const complete = true"},
            )
            source_file = FileAsset(
                project_id=f.project,
                tenant_id=f.tenant,
                name="File",
                filename="original.txt",
                blob_key="source/file",
                size_bytes=len(payload),
                content_type="text/plain",
            )
            with library_folder_scope(source_folder):
                owner.add_all([source_app, source_file])
                owner.commit()
            request = {
                "operation": "copy",
                "destination_id": str(root),
                "binding": binding,
                "items": [{"type": "folder", "id": str(source_folder)}],
            }
            owner.add(
                LibraryTransfer(
                    id=job_id,
                    project_id=f.project,
                    tenant_id=f.tenant,
                    principal_kind="user",
                    principal_id=user.user_id,
                    request=request,
                    created_at=utcnow(),
                    updated_at=utcnow(),
                )
            )
            owner.commit()
    try:
        with principal_scope(None), access_context.scheduler_access_scope():
            lease, admitted = claim(job_id)
            control = TransferControl(job_id, lease)
            with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
                build_plan(session, f.project, user, admitted["request"], control)
            if cancel_file:
                with pytest.raises(TransferCancelled):
                    run_copy(f.project, f.tenant, request, control)
                assert control.finish("cancelled") is False
                with ledger_session() as session:
                    job = session.get(LibraryTransfer, job_id)
                    assert job.state == "cancelled" and job.completed == job.results_count == 2
                    assert job.message == "Copies already completed remain in the destination."
                assert len(staged_keys) == 1 and not storage.exists(staged_keys[0])
                assert storage.get("source/file") == payload
                return
            run_copy(f.project, f.tenant, request, control)
            # A duplicate delivery after the last content COMMIT resumes the
            # same ledger, rather than creating the folder or bytes twice.
            run_copy(f.project, f.tenant, request, control)
            assert control.finish("succeeded")
            with ledger_session() as session:
                job = session.get(LibraryTransfer, job_id)
                entries = session.exec(
                    select(LibraryTransferEntry)
                    .where(
                        LibraryTransferEntry.job_id == job_id,
                    )
                    .order_by(col(LibraryTransferEntry.ordinal))
                ).all()
                assert job.completed == job.total == job.results_count == len(entries) == 3
                assert all(entry.state == "copied" for entry in entries)
                copied_folder = uuid.UUID(entries[0].target["id"])
                targets = {entry.source_type: uuid.UUID(entry.target["id"]) for entry in entries}
            with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
                for kind in ("file", "app_workspace"):
                    placement = session.get(AssetFolderPlacement, (f.project, kind, targets[kind]))
                    assert placement.folder_id == copied_folder
                copied_file = session.get(FileAsset, targets["file"])
                assert copied_file.blob_key != "source/file"
                assert storage.get(copied_file.blob_key) == payload
                assert session.get(AppWorkspace, targets["app_workspace"]).source_files == {
                    "src/main.ts": "export const complete = true"
                }
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM domain_events WHERE actor_id=CAST(:u AS uuid)"),
                {"u": user.user_id},
            )
            connection.execute(
                text("DELETE FROM asset_edges WHERE created_by=CAST(:u AS uuid)"),
                {"u": user.user_id},
            )
            connection.execute(text("DELETE FROM projects WHERE id=:p"), {"p": f.project})
