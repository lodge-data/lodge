"""Original document archives include every child and recheck newly restricted children."""

import io
import json
import os
import uuid
import zipfile

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.db import session as db_sessions
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.assets.library_transfers import LibraryTransfer
from backend.models.base import utcnow
from backend.models.documents.documents import Document, DocumentChunk, DocumentElement
from backend.modules.library import operations
from backend.modules.library.transfers import archive_io, archive_run
from backend.modules.library.transfers.control import ledger_session
from backend.modules.library.transfers.download import library_download_or_404
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.read_bindings import capture_viewer_binding
from backend.modules.permissions.data_access.store import intern_requirements
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.workers import access_context, runtime
from backend.workers.library_transfers import run_library_transfer


def test_archive_streams_all_document_children_and_holds_bytes_after_new_child_restriction(
    monkeypatch, tmp_path, engine, owner_engine, access_fixture
):
    f = access_fixture
    storage = LocalFilesystemBackend(tmp_path)
    content = "Complete original 文" * 10000
    storage.put("original.txt", content.encode())
    monkeypatch.setattr(archive_io, "get_object_storage", lambda: storage)
    monkeypatch.setattr(archive_run, "get_object_storage", lambda: storage)
    monkeypatch.setattr(db_sessions, "_session_factory", lambda: Session(engine))
    monkeypatch.setattr(access_context, "_worker_pid", os.getpid())
    monkeypatch.setattr(runtime, "get_session", lambda: Session(owner_engine))
    user = AuthUser(
        user_id=f.principal.principal_id,
        email="reader@example.test",
        display_name="Reader",
        tenant_id=f.tenant,
    )
    with tenant_scope(f.tenant), principal_scope(f.principal):
        binding = capture_viewer_binding(user)
    job_id = uuid.uuid4()
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        operations.project_root(session, f.project)
        source = Document(
            project_id=f.project,
            tenant_id=f.tenant,
            title="Original document",
            source_path="original.txt",
            original_blob_key="original.txt",
            chunk_count=1051,
        )
        session.add(source)
        session.flush()
        source_id = source.id
        chunks = [
            DocumentChunk(
                document_id=source_id,
                tenant_id=f.tenant,
                chunk_index=index,
                content=f"{index}:" + "Full chunk 文" * 1000,
            )
            for index in range(1051)
        ]
        session.add_all(chunks)
        session.add(
            DocumentElement(
                document_id=source_id,
                tenant_id=f.tenant,
                element_index=0,
                element_id="full-element",
                element_type="text",
                text=content,
                text_as_html="<p>Complete</p>",
                section_path=["Full original section"],
            )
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
                    "items": [{"type": "document", "id": str(source_id)}],
                    "binding": binding,
                },
                created_at=utcnow(),
                updated_at=utcnow(),
            )
        )
        session.commit()
        last_chunk = chunks[-1].id
    with principal_scope(None), access_context.scheduler_access_scope():
        run_library_transfer.fn(str(job_id))
        with ledger_session() as session:
            job = session.get(LibraryTransfer, job_id)
            assert job.state == "succeeded" and job.completed == 1
            key = job.archive_key
    with zipfile.ZipFile(io.BytesIO(storage.get(key))) as archive:
        chunks = json.loads(
            archive.read(next(path for path in archive.namelist() if path.endswith("/chunks.json")))
        )
        assert len(chunks) == 1051 and chunks[-1]["content"] == "1050:" + "Full chunk 文" * 1000
        assert (
            archive.read(
                next(path for path in archive.namelist() if path.endswith(" original.txt"))
            )
            == content.encode()
        )
        elements = json.loads(
            archive.read(
                next(path for path in archive.namelist() if path.endswith("/elements.json"))
            )
        )
        assert elements[0]["text"] == content
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert library_download_or_404(session, job_id, user, key).key == key
    with tenant_scope(f.tenant), Session(owner_engine) as session:
        floor = intern_requirements(
            session,
            f.project,
            AccessRequirements(
                scopes=frozenset({ScopeRequirement(f.dimension, frozenset({f.second}))})
            ),
        )
        session.execute(
            text("UPDATE document_chunks SET own_access_tuple_id=:floor WHERE id=:id"),
            {"floor": floor, "id": last_chunk},
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert session.get(Document, source_id) is not None
        with pytest.raises(HTTPException) as held:
            library_download_or_404(session, job_id, user, key)
        assert held.value.status_code == 404
