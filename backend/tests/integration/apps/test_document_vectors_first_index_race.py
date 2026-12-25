"""Two first-time vectors runs for one new collection both index their documents.

An organization's first documents are indexed concurrently right after a search
model is connected. Both runs found no vector table, both created it, and the
loser failed on ``pg_type_typname_nsp_index``; the retry drain then rolled back
the chunks that run had written. This drives two full runs (chunks, then
vectors) on separate connections and worker threads, holds both at the
collection check so they create the table at the same moment, and settles each
run the way the retry drain does: commit on success, roll back on any failure.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Iterator
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine, make_url
from sqlmodel import Session

import backend.core.vectors.collections as collections_module
import backend.modules.object_storage.factory as factory_module
from backend.core.ingestion.source_blobs import source_blob_key
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.vectors.pgvector import PgVectorStore
from backend.models.documents.documents import Document
from backend.modules.asset_graph.assets import document_vectors as document_vectors_module
from backend.modules.asset_graph.assets import ensure_asset_registrations
from backend.modules.asset_graph.assets.document_chunks import DOCUMENTS_PARTITION_SPEC
from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key
from backend.modules.asset_graph.dispatch.single import dispatch_single_asset
from backend.modules.asset_graph.runtime.runner import RunStatus
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.unit.apps.test_asset_document_vectors import FakeEmbedder

pytestmark = pytest.mark.integration

_TEXT = (
    "Lorem ipsum dolor sit amet, consectetur adipiscing elit. Sed do eiusmod "
    "tempor incididunt ut labore et dolore magna aliqua. Ut enim ad minim veniam, "
    "quis nostrud exercitation ullamco laboris nisi ut aliquip ex ea commodo."
)


@pytest.fixture
def new_collection(owner_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[str]:
    """A collection name no table exists for yet, dropped afterwards."""
    name = f"race_vectors_{uuid.uuid4().hex[:12]}"
    monkeypatch.setattr(collections_module, "DOCUMENT_VECTOR_COLLECTION", name)
    monkeypatch.setattr(document_vectors_module, "DOCUMENT_VECTOR_COLLECTION", name)
    try:
        yield name
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM vector_access_collections WHERE table_name = :name"),
                {"name": name},
            )
            connection.execute(text(f'DROP TABLE IF EXISTS "{name}"'))


def _blob_document(owner_engine: Engine, storage: LocalFilesystemBackend, f: AccessFixture):
    with Session(owner_engine) as session:
        document = Document(
            title="first-index.txt",
            source_path="first-index.txt",
            mime_type="text/plain",
            project_id=f.project,
            tenant_id=f.tenant,
            chunk_count=0,
            processing_status="pending_embedding",
        )
        session.add(document)
        session.flush()
        document.original_blob_key = source_blob_key(project_id=f.project, document_id=document.id)
        storage.put(document.original_blob_key, _TEXT.encode("utf-8"))
        add_partition_key(session, DOCUMENTS_PARTITION_SPEC, str(document.id))
        session.commit()
        return document.id


def test_concurrent_first_vectors_runs_both_complete_with_their_chunks(
    owner_engine: Engine,
    database_url: str,
    access_fixture: AccessFixture,
    new_collection: str,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    f = access_fixture
    storage = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr(factory_module, "get_object_storage", lambda: storage)
    monkeypatch.setattr(document_vectors_module, "_embedder", FakeEmbedder(dim=4))
    ensure_asset_registrations()
    document_ids = [_blob_document(owner_engine, storage, f) for _ in range(2)]

    owner_url = make_url(database_url).set(drivername="postgresql")
    dsn = owner_url.render_as_string(hide_password=False)
    per_thread = threading.local()
    monkeypatch.setattr(document_vectors_module, "_get_vector_store", lambda: per_thread.store)

    # Hold both runs at their first collection check so both find no table.
    at_collection_check = threading.Barrier(2, timeout=30)
    ensure_exists = PgVectorStore.ensure_collection_exists

    async def ensure_together(self, name: str, dimension: int) -> None:
        if not getattr(per_thread, "met", False):
            per_thread.met = True
            at_collection_check.wait()
        await ensure_exists(self, name, dimension)

    monkeypatch.setattr(PgVectorStore, "ensure_collection_exists", ensure_together)

    failures: dict[uuid.UUID, list[str]] = {}

    def index(document_id: uuid.UUID) -> None:
        per_thread.store = PgVectorStore(dsn, min_size=1, max_size=1)
        try:
            with Session(owner_engine) as session, tenant_scope(f.tenant):
                run = dispatch_single_asset(
                    session, "document.vectors", partition_key=str(document_id)
                )
                failed = [
                    f"{item.key}: {item.error}"
                    for item in run.per_asset
                    if item.status != RunStatus.SUCCESS
                ]
                if failed:
                    session.rollback()
                else:
                    session.commit()
                failures[document_id] = failed
        finally:
            per_thread.store.terminate()

    threads = [threading.Thread(target=index, args=(doc_id,)) for doc_id in document_ids]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=120)

    assert failures == {doc_id: [] for doc_id in document_ids}
    with Session(owner_engine) as session:
        for document_id in document_ids:
            document = session.get(Document, document_id)
            assert document is not None
            chunks = document_vectors_module._document_chunks(session, document_id)
            assert document.processing_status == "complete"
            assert document.processing_error is None
            assert len(chunks) >= 1
            assert document.chunk_count == len(chunks)
            vectors = session.execute(
                text(f'SELECT count(*) FROM "{new_collection}" WHERE metadata->>:key = :id'),
                {"key": "document_id", "id": str(document_id)},
            ).scalar_one()
            assert vectors == len(chunks)
