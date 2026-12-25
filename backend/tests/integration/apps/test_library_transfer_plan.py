"""Recursive bulk selections freeze complete pages without duplicate children."""

from __future__ import annotations

import os
import uuid

from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

from backend.core.auth.base import AuthUser
from backend.core.middleware.library_context import library_folder_scope
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.assets.library_transfers import LibraryTransfer, LibraryTransferEntry
from backend.models.base import utcnow
from backend.models.documents.documents import Document
from backend.modules.library import operations as library
from backend.modules.library.transfers.control import TransferControl, claim, ledger_session
from backend.modules.library.transfers.plan import build_plan
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.workers import access_context, runtime


def test_complete_folder_plan_pages_and_prunes_redundant_selected_descendants(
    monkeypatch, engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
):
    f = access_fixture
    job_id = uuid.uuid4()
    actor = AuthUser(
        user_id=f.principal.principal_id,
        email="reader@example.test",
        display_name="Reader",
        tenant_id=f.tenant,
    )
    with tenant_scope(f.tenant), Session(owner_engine) as owner:
        owner.execute(
            text("UPDATE users SET tenant_id=:tenant WHERE id=CAST(:id AS uuid)"),
            {"tenant": f.tenant, "id": actor.user_id},
        )
        root = library.project_root(owner, f.project)
        folder = library.create_folder(owner, f.project, root, "Source folder")
        documents = [
            Document(
                project_id=f.project,
                tenant_id=f.tenant,
                title=f"Document {index:04d}",
                source_path=f"file-{index}.txt",
            )
            for index in range(1003)
        ]
        with principal_scope(f.principal), library_folder_scope(folder):
            owner.add_all(documents)
            owner.commit()
        selected = documents[-1].id
        owner.add(
            LibraryTransfer(
                id=job_id,
                project_id=f.project,
                tenant_id=f.tenant,
                principal_kind="user",
                principal_id=actor.user_id,
                request={
                    "operation": "copy",
                    "items": [
                        {"type": "document", "id": str(selected)},
                        {"type": "folder", "id": str(folder)},
                    ],
                },
                created_at=utcnow(),
                updated_at=utcnow(),
            )
        )
        owner.commit()
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    monkeypatch.setattr(runtime, "get_session", lambda: Session(owner_engine))
    with principal_scope(None), access_context.scheduler_access_scope():
        lease, admitted = claim(job_id)
        control = TransferControl(job_id, lease)
        checkpoints = []
        checkpoint = control.checkpoint

        def observe_checkpoint(**kwargs):
            checkpoints.append(kwargs)
            checkpoint(**kwargs)

        monkeypatch.setattr(control, "checkpoint", observe_checkpoint)
        with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
            build_plan(session, f.project, actor, admitted["request"], control)
        # Cancellation remains time bounded; a thousand small files must not
        # create a thousand separate progress transactions.
        assert len(checkpoints) < 100
        with ledger_session() as session:
            job = session.get(LibraryTransfer, job_id)
            entries = session.exec(
                select(LibraryTransferEntry)
                .where(LibraryTransferEntry.job_id == job_id)
                .order_by(col(LibraryTransferEntry.ordinal))
            ).all()
            assert job.plan_ready and job.total == len(entries) == 1004
            assert entries[0].source_id == folder and entries[0].parent_id is None
            assert len({(entry.source_type, entry.source_id) for entry in entries}) == 1004
            assert all(entry.parent_id == folder for entry in entries[1:])
            assert entries[-1].source_id == selected
        assert control.start_plan() is False
