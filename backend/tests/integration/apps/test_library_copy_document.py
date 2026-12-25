"""Whole originals and every extracted child retain independent copy restrictions."""

from __future__ import annotations

import json
import uuid
from datetime import timedelta

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, select

from backend.core.auth.base import AuthUser
from backend.core.middleware.library_context import library_folder_scope
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.assets.graph_executions import AssetGraphExecution
from backend.models.assets.library_transfers import LibraryTransfer, LibraryTransferEntry
from backend.models.base import utcnow
from backend.models.documents.documents import Document, DocumentChunk, DocumentElement
from backend.modules.library import operations
from backend.modules.library.authorization import authorize_call
from backend.modules.library.transfers import blob_stream
from backend.modules.library.transfers.copy_document import clone_document
from backend.modules.object_storage import transaction_writes
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import access_fixture as access_fixture


@pytest.mark.parametrize("child_admitted", [False, True])
def test_document_copy_requires_all_children_and_preserves_full_content_and_floors(
    monkeypatch,
    tmp_path,
    engine,
    owner_engine,
    access_fixture,
    child_admitted,
):
    from backend.modules.asset_graph.dispatch import single

    f = access_fixture
    user = AuthUser(
        user_id=f.principal.principal_id,
        email="reader@example.test",
        display_name="Reader",
        tenant_id=f.tenant,
    )
    storage = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr(blob_stream, "get_object_storage", lambda: storage)
    monkeypatch.setattr(transaction_writes, "get_object_storage", lambda: storage)
    # Native proof checks the durable queue record; no external broker is needed.
    monkeypatch.setattr(
        single, "schedule_asset_graph_drain_after_commit", lambda session, *, delay_ms=0: None
    )
    content = "Complete independently restricted content\n" * 5000
    storage.put("source/document", content.encode(), content_type="text/plain")
    job_id, lease = uuid.uuid4(), uuid.uuid4()
    with tenant_scope(f.tenant), Session(owner_engine) as owner:
        root = operations.project_root(owner, f.project)
        source = Document(
            project_id=f.project,
            tenant_id=f.tenant,
            title="Original",
            source_path="original.txt",
            original_blob_key="source/document",
        )
        owner.add(source)
        owner.flush()
        source_id = source.id
        chunk = DocumentChunk(
            document_id=source.id,
            tenant_id=f.tenant,
            chunk_index=0,
            content=content,
            token_count=30000,
            metadata_json={"full": ["evidence"]},
        )
        element = DocumentElement(
            document_id=source.id,
            tenant_id=f.tenant,
            element_index=0,
            element_id="source-element",
            element_type="text",
            text=content,
            text_as_html="<p>Complete</p>",
            section_path=["Full section"],
        )
        owner.add_all([chunk, element])
        owner.flush()
        floor = intern_requirements(
            owner,
            f.project,
            AccessRequirements(
                scopes=frozenset({ScopeRequirement(f.dimension, frozenset({f.second}))}),
            ),
        )
        for table, identity in (("document_chunks", chunk.id), ("document_elements", element.id)):
            owner.execute(
                text(f"UPDATE {table} SET own_access_tuple_id=:t WHERE id=:i"),
                {"t": floor, "i": identity},
            )
        replace_principal_grants(
            owner,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=job_id,
            key_ids=[f.second] if child_admitted else [],
        )
        owner.add(
            LibraryTransfer(
                id=job_id,
                project_id=f.project,
                tenant_id=f.tenant,
                principal_kind="user",
                principal_id=user.user_id,
                state="running",
                plan_ready=True,
                total=1,
                request={
                    "operation": "copy",
                    "items": [{"type": "document", "id": str(source_id)}],
                },
                lease_token=lease,
                lease_until=utcnow() + timedelta(minutes=5),
                created_at=utcnow(),
                updated_at=utcnow(),
            )
        )
        owner.flush()
        owner.add(
            LibraryTransferEntry(
                job_id=job_id,
                ordinal=0,
                source_type="document",
                source_id=source_id,
                name="Original",
                relative_path="Original",
            )
        )
        owner.commit()
    try:
        with tenant_scope(f.tenant), principal_scope(f.principal), library_folder_scope(root):
            if not child_admitted:
                with Session(engine) as session, pytest.raises(DBAPIError, match="not available"):
                    clone_document(session, f.project, source_id, user, job_id, lambda: None)
                assert not list((tmp_path / "library").rglob("*"))
                return
            with Session(engine) as session:
                target, captured = clone_document(
                    session, f.project, source_id, user, job_id, lambda: None
                )
                target_id = target.id
                assert target.original_blob_key != "source/document"
                assert storage.get(target.original_blob_key) == content.encode()
                assert target.chunk_count == 1 and captured
                copied_chunk = session.exec(
                    select(DocumentChunk).where(DocumentChunk.document_id == target.id)
                ).one()
                copied_element = session.exec(
                    select(DocumentElement).where(DocumentElement.document_id == target.id)
                ).one()
                assert copied_chunk.content == content and copied_chunk.metadata_json == {
                    "full": ["evidence"]
                }
                assert copied_element.text == content and copied_element.section_path == [
                    "Full section"
                ]
                execution = session.exec(
                    select(AssetGraphExecution).where(
                        AssetGraphExecution.partition_key == str(target.id),
                    )
                ).one()
                assert execution.asset_key == "document.vectors" and execution.status == "queued"
                params = {
                    "project": f.project,
                    "job": job_id,
                    "lease": lease,
                    "source": json.dumps(
                        {
                            "type": "document",
                            "id": str(source_id),
                            "tuple_ids": sorted(map(str, captured)),
                        }
                    ),
                    "target": json.dumps({"type": "document", "id": str(target.id)}),
                }
                authorize_call(session, user, "transfer_record", params)
                session.execute(
                    text(
                        "SELECT lodge_library_transfer_record(:project,:job,:lease,"
                        "CAST(:source AS jsonb),CAST(:target AS jsonb))"
                    ),
                    params,
                )
                session.commit()
            with Session(owner_engine) as owner:
                for table in ("document_chunks", "document_elements"):
                    owner.execute(
                        text(f"UPDATE {table} SET own_access_tuple_id=NULL WHERE document_id=:d"),
                        {"d": source_id},
                    )
                replace_principal_grants(
                    owner,
                    f.project,
                    f.principal,
                    source_kind="direct",
                    source_id=job_id,
                    key_ids=[],
                )
                owner.commit()
            with Session(engine) as session:
                assert session.get(Document, source_id) is not None
                assert session.get(Document, target_id) is None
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
