"""Tests for the document.vectors @asset."""

from __future__ import annotations

import uuid
from types import MappingProxyType
from typing import Optional

import pytest
from sqlmodel import Session

from backend.core.embeddings.base import EmbeddingProvider
from backend.core.ingestion.source_blobs import source_blob_key
from backend.core.vectors.base import VectorRecord, VectorSearchResult, VectorStore
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.projects.projects import Project
from backend.modules.asset_graph import RunContext, get_asset
from backend.modules.asset_graph.assets import document_vectors as document_vectors_module
from backend.modules.asset_graph.assets.document_vectors import (
    DocumentVectorsError,
    materialize_document_vectors,
    register_document_vectors_asset,
)
from backend.modules.asset_graph.core.registry import _clear_registry
from backend.modules.object_storage import factory as object_storage_factory
from backend.modules.object_storage.local import LocalFilesystemBackend

pytestmark = pytest.mark.unit

_ORIGINAL = (
    "Lorem ipsum dolor sit amet, consectetur adipiscing elit. Sed do eiusmod "
    "tempor incididunt ut labore et dolore magna aliqua. Ut enim ad minim veniam."
).encode("utf-8")


# ---------------------------------------------------------------------
# Fakes — no network, no asyncpg pool. The real OpenAI client and
# PgVectorStore are exercised by integration tests / E2E.
# ---------------------------------------------------------------------


class FakeEmbedder(EmbeddingProvider):
    """Deterministic embedder: each text becomes a 4-dim vector of
    its length / float(max_len). Tests can assert the upsert
    payload without coupling to any specific model output."""

    def __init__(self, dim: int = 4) -> None:
        self._dim = dim
        self.call_count = 0

    def dimension(self) -> int:
        return self._dim

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        self.call_count += 1
        return [[float(len(t)) for _ in range(self._dim)] for t in texts]

    async def embed_query(self, query: str) -> list[float]:
        return [float(len(query)) for _ in range(self._dim)]

    def supports_batch(self) -> bool:
        return False


class FakeVectorStore(VectorStore):
    """In-memory vector store for asset tests. Tracks upsert /
    delete_by_metadata / ensure_collection calls so tests can
    assert wipe-and-replace ordering."""

    def __init__(self) -> None:
        self.records: dict[str, VectorRecord] = {}
        self.ensure_calls: list[tuple[str, int]] = []
        self.delete_metadata_calls: list[dict] = []

    async def upsert(self, records: list[VectorRecord]) -> int:
        for r in records:
            self.records[r.id] = r
        return len(records)

    async def search(
        self,
        query_vector: list[float],
        top_k: int = 10,
        filter_metadata: Optional[dict] = None,
    ) -> list[VectorSearchResult]:
        return []  # not exercised by these tests

    async def delete(self, ids: list[str]) -> int:
        n = 0
        for vid in ids:
            if self.records.pop(vid, None) is not None:
                n += 1
        return n

    async def delete_by_metadata(self, filter_metadata: dict) -> int:
        if not filter_metadata:
            raise ValueError("delete_by_metadata requires at least one filter key")
        self.delete_metadata_calls.append(dict(filter_metadata))
        matching_ids = [
            rid
            for rid, rec in self.records.items()
            if all(str(rec.metadata.get(k)) == str(v) for k, v in filter_metadata.items())
        ]
        for rid in matching_ids:
            del self.records[rid]
        return len(matching_ids)

    async def ensure_collection(self, name: str, dimension: int) -> None:
        self.ensure_calls.append((name, dimension))


# ---------------------------------------------------------------------
# Fixtures — register the asset (other test modules may have cleared
# the registry) + swap in fakes for the embedder + vector store.
# ---------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _ensure_registered():
    _clear_registry()
    register_document_vectors_asset()
    # document.chunks must also be registered for
    # the deps={"document.chunks"} reference to resolve at any
    # future DAG-build call. The registry doesn't validate deps
    # at decoration time (lazy), but a future test that calls
    # build_graph would need the upstream registered.
    yield
    _clear_registry()


@pytest.fixture
def fake_embedder():
    embedder = FakeEmbedder(dim=4)
    document_vectors_module._embedder = embedder
    yield embedder
    document_vectors_module._embedder = None


@pytest.fixture
def fake_vector_store():
    store = FakeVectorStore()
    document_vectors_module._vector_store = store
    yield store
    document_vectors_module._vector_store = None


# ---------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------


def _make_doc(
    db_session: Session,
    project: Project,
    title: str = "vec-probe",
) -> Document:
    doc = Document(
        title=title,
        source_path=f"/probe/{title}",
        mime_type="text/plain",
        project_id=project.id,
        chunk_count=0,
        processing_status="complete",
    )
    db_session.add(doc)
    db_session.commit()
    db_session.refresh(doc)
    return doc


def _seed_chunks(
    db_session: Session,
    doc: Document,
    pieces: list[str],
) -> list[DocumentChunk]:
    chunks: list[DocumentChunk] = []
    for i, content in enumerate(pieces):
        chunk = DocumentChunk(
            document_id=doc.id,
            chunk_index=i,
            content=content,
            token_count=max(1, len(content) // 4),
        )
        db_session.add(chunk)
        chunks.append(chunk)
    doc.chunk_count = len(pieces)
    db_session.add(doc)
    db_session.commit()
    for c in chunks:
        db_session.refresh(c)
    return chunks


def _make_context(db_session: Session, partition_key: str | None) -> RunContext:
    return RunContext(
        session=db_session,
        upstream=MappingProxyType({}),
        now=__import__("datetime").datetime.now(__import__("datetime").timezone.utc),
        partition_key=partition_key,
    )


# ---------------------------------------------------------------------
# Test classes
# ---------------------------------------------------------------------


class TestRegistration:
    def test_asset_registered_with_correct_metadata(self) -> None:
        defn = get_asset("document.vectors")
        assert defn.key == "document.vectors"
        assert defn.group == "ingestion"
        assert "document.chunks" in defn.deps


class TestMissingInputs:
    def test_missing_partition_key_raises(
        self,
        db_session: Session,
        fake_embedder,
        fake_vector_store,
    ) -> None:
        ctx = _make_context(db_session, partition_key=None)
        with pytest.raises(DocumentVectorsError):
            materialize_document_vectors(context=ctx)

    def test_invalid_partition_key_raises(
        self,
        db_session: Session,
        fake_embedder,
        fake_vector_store,
    ) -> None:
        ctx = _make_context(db_session, partition_key="not-a-uuid")
        with pytest.raises(DocumentVectorsError):
            materialize_document_vectors(context=ctx)

    def test_missing_document_raises(
        self,
        db_session: Session,
        fake_embedder,
        fake_vector_store,
    ) -> None:
        ctx = _make_context(db_session, partition_key=str(uuid.uuid4()))
        with pytest.raises(DocumentVectorsError):
            materialize_document_vectors(context=ctx)


class TestRematerialize:
    def test_embeds_chunks_and_upserts_vectors(
        self,
        db_session: Session,
        project: Project,
        fake_embedder,
        fake_vector_store,
    ) -> None:
        """Happy path: chunk rows in DB → embedder called once →
        vector_store.upsert receives one record per chunk with the
        correct metadata."""
        doc = _make_doc(db_session, project)
        chunks = _seed_chunks(db_session, doc, ["alpha content", "beta content"])
        ctx = _make_context(db_session, partition_key=str(doc.id))

        result = materialize_document_vectors(context=ctx)

        assert result["document_id"] == str(doc.id)
        assert result["vector_count"] == 2
        assert doc.processing_status == "complete"
        assert doc.processing_error is None
        assert doc.chunk_count == 2
        assert fake_embedder.call_count == 1
        assert len(fake_vector_store.records) == 2
        for chunk in chunks:
            rec = fake_vector_store.records[str(chunk.id)]
            assert rec.content == chunk.content
            assert rec.metadata["document_id"] == str(doc.id)
            assert rec.metadata["project_id"] == str(project.id)
            assert rec.metadata["chunk_index"] == chunk.chunk_index

    def test_wipes_old_vectors_before_upsert(
        self,
        db_session: Session,
        project: Project,
        fake_embedder,
        fake_vector_store,
    ) -> None:
        """Old asset-written vectors (carrying metadata.document_id)
        for this doc must be removed before the new upsert lands.
        Otherwise residual rotated-UUID rows accumulate across
        rematerializations."""
        doc = _make_doc(db_session, project)
        # Pre-seed an old vector with a UUID that's NOT in the
        # current chunk set (simulates a prior rematerialize).
        stale_id = str(uuid.uuid4())
        fake_vector_store.records[stale_id] = VectorRecord(
            id=stale_id,
            embedding=[0.0, 0.0, 0.0, 0.0],
            metadata={"document_id": str(doc.id), "chunk_index": 99},
            content="stale content from previous rematerialize",
        )
        # Seed current chunks (current state).
        _seed_chunks(db_session, doc, ["fresh chunk content"])
        ctx = _make_context(db_session, partition_key=str(doc.id))

        materialize_document_vectors(context=ctx)

        assert stale_id not in fake_vector_store.records
        assert fake_vector_store.delete_metadata_calls == [{"document_id": str(doc.id)}]

    def test_other_documents_vectors_untouched(
        self,
        db_session: Session,
        project: Project,
        fake_embedder,
        fake_vector_store,
    ) -> None:
        """delete_by_metadata is scoped to this document — sibling
        documents' vectors must survive."""
        doc_a = _make_doc(db_session, project, title="doc-a")
        doc_b = _make_doc(db_session, project, title="doc-b")
        # Pre-seed a vector for doc_b. Asset is invoked for doc_a.
        sibling_id = str(uuid.uuid4())
        fake_vector_store.records[sibling_id] = VectorRecord(
            id=sibling_id,
            embedding=[0.1, 0.2, 0.3, 0.4],
            metadata={"document_id": str(doc_b.id), "chunk_index": 0},
            content="doc-b content",
        )
        _seed_chunks(db_session, doc_a, ["doc-a chunk content"])
        ctx = _make_context(db_session, partition_key=str(doc_a.id))

        materialize_document_vectors(context=ctx)

        assert sibling_id in fake_vector_store.records
        assert fake_vector_store.records[sibling_id].metadata["document_id"] == str(doc_b.id)


class TestEmptyPath:
    def test_no_chunks_wipes_residuals_and_returns_zero(
        self,
        db_session: Session,
        project: Project,
        fake_embedder,
        fake_vector_store,
    ) -> None:
        """A document with zero chunks (e.g. extraction failed)
        still wipes any residual vectors so a search query won't
        return stale hits, and reports vector_count=0 without
        invoking the embedder."""
        doc = _make_doc(db_session, project)
        residual_id = str(uuid.uuid4())
        fake_vector_store.records[residual_id] = VectorRecord(
            id=residual_id,
            embedding=[0.5, 0.5, 0.5, 0.5],
            metadata={"document_id": str(doc.id), "chunk_index": 0},
            content="residual",
        )
        ctx = _make_context(db_session, partition_key=str(doc.id))

        result = materialize_document_vectors(context=ctx)

        assert result["vector_count"] == 0
        assert residual_id not in fake_vector_store.records
        assert fake_embedder.call_count == 0
        assert doc.processing_status == "skipped_permanent"
        assert doc.processing_error == "no_chunks"
        assert doc.chunk_count == 0


class TestChunksMissingWithStoredOriginal:
    """Chunk rows can be gone while the original is stored: a run whose vectors
    step failed is rolled back whole, chunks included. The next vectors-only run
    must not conclude there is nothing to index."""

    @pytest.fixture
    def stored_original(
        self, db_session: Session, project: Project, tmp_path, monkeypatch: pytest.MonkeyPatch
    ) -> tuple[LocalFilesystemBackend, Document]:
        """A pending document with an original key and no chunk rows; the
        object is not written, so each test decides whether it is readable."""
        storage = LocalFilesystemBackend(tmp_path)
        monkeypatch.setattr(object_storage_factory, "get_object_storage", lambda: storage)
        doc = _make_doc(db_session, project)
        doc.original_blob_key = source_blob_key(project_id=project.id, document_id=doc.id)
        doc.processing_status = "pending_embedding"
        db_session.add(doc)
        db_session.commit()
        return storage, doc

    def test_rechunks_the_original_and_completes(
        self, db_session: Session, fake_embedder, fake_vector_store, stored_original
    ) -> None:
        storage, doc = stored_original
        storage.put(doc.original_blob_key, _ORIGINAL)

        result = materialize_document_vectors(context=_make_context(db_session, str(doc.id)))

        chunks = document_vectors_module._document_chunks(db_session, doc.id)
        assert len(chunks) >= 1
        assert result["vector_count"] == len(chunks)
        assert {record.id for record in fake_vector_store.records.values()} == {
            str(chunk.id) for chunk in chunks
        }
        assert doc.processing_status == "complete"
        assert doc.processing_error is None
        assert doc.chunk_count == len(chunks)

    def test_unreadable_original_fails_the_run_instead_of_skipping_the_document(
        self, db_session: Session, fake_embedder, fake_vector_store, stored_original
    ) -> None:
        _, doc = stored_original

        with pytest.raises(DocumentVectorsError, match="could not be read"):
            materialize_document_vectors(context=_make_context(db_session, str(doc.id)))

        assert doc.processing_status == "pending_embedding"
        assert doc.processing_error is None
        assert fake_embedder.call_count == 0


class TestNoSearchModel:
    def test_waits_pending_embedding_without_failing_the_run(
        self,
        db_session: Session,
        project: Project,
        fake_vector_store,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """With no search model the document keeps its chunks and waits, and
        the run finishes, so the pending-embedding sweep can queue it again
        once a model is connected."""
        from backend.core.embeddings.tenant_routing import TenantRoutingEmbedder
        from backend.core.llm.dispatch import EmbeddingModelMissingError

        def no_model():
            raise EmbeddingModelMissingError()

        monkeypatch.setattr(document_vectors_module, "_embedder", TenantRoutingEmbedder(no_model))
        doc = _make_doc(db_session, project)
        _seed_chunks(db_session, doc, ["first", "second"])
        doc.processing_status = "pending_embedding"
        db_session.add(doc)
        db_session.commit()

        result = materialize_document_vectors(context=_make_context(db_session, str(doc.id)))

        assert result["vector_count"] == 0
        assert doc.processing_status == "pending_embedding"
        assert doc.chunk_count == 2
        assert fake_vector_store.records == {}


class TestRepeatedInvocations:
    def test_two_consecutive_calls_share_event_loop(
        self,
        db_session: Session,
        project: Project,
        fake_embedder,
        fake_vector_store,
    ) -> None:
        """Two consecutive compute calls in the same thread must
        succeed. Pin the persistent-loop fix: ``asyncio.run`` would
        tear down the loop between calls and the second call would
        crash with a different-loop RuntimeError on a real pgvector
        pool. The fakes don't bind to a loop the same way, but the
        test asserts the contract holds across boundaries that
        would have surfaced the regression in production.

        The bug pattern: PgVectorStore singleton holds an asyncpg
        pool created on loop A; ``asyncio.run`` tears down loop A;
        second compute call's ``asyncio.run`` creates loop B; pool
        operations attempt to use connections bound to dead loop A
        and raise RuntimeError. The fix swaps ``asyncio.run`` for
        ``loop.run_until_complete`` on a thread-local persistent
        loop."""
        doc_a = _make_doc(db_session, project, title="doc-a")
        doc_b = _make_doc(db_session, project, title="doc-b")
        _seed_chunks(db_session, doc_a, ["doc-a chunk content"])
        _seed_chunks(db_session, doc_b, ["doc-b chunk content"])

        result_a = materialize_document_vectors(
            context=_make_context(db_session, partition_key=str(doc_a.id)),
        )
        result_b = materialize_document_vectors(
            context=_make_context(db_session, partition_key=str(doc_b.id)),
        )
        assert result_a["vector_count"] == 1
        assert result_b["vector_count"] == 1
        assert len(fake_vector_store.records) == 2


class TestEmbedderInvariant:
    def test_length_mismatch_refuses_upsert(
        self,
        db_session: Session,
        project: Project,
        fake_vector_store,
    ) -> None:
        """A misconfigured embedder that returns fewer vectors than
        chunks must surface as DocumentVectorsError, not silently
        zip-truncate the upsert payload. Pre-seed a stale record so
        the assertion ``upsert never ran`` is meaningful — without
        the stale record the empty post-state would pass even if
        the wipe-then-upsert ordering was reversed."""

        class BrokenEmbedder(FakeEmbedder):
            async def embed_texts(self, texts: list[str]) -> list[list[float]]:
                # Return 1 vector for any number of texts.
                return [[0.0, 0.0, 0.0, 0.0]]

        document_vectors_module._embedder = BrokenEmbedder()
        try:
            doc = _make_doc(db_session, project)
            _seed_chunks(db_session, doc, ["alpha content", "beta content"])
            # Pre-seed a stale record for the same document. The
            # length-mismatch error fires *before* the wipe in
            # _rematerialize_vectors (embed comes first), so the
            # stale record must remain after the failed call —
            # confirming no wipe ran AND no upsert ran.
            stale_id = str(uuid.uuid4())
            fake_vector_store.records[stale_id] = VectorRecord(
                id=stale_id,
                embedding=[1.0, 1.0, 1.0, 1.0],
                metadata={"document_id": str(doc.id), "chunk_index": 0},
                content="stale content",
            )
            ctx = _make_context(db_session, partition_key=str(doc.id))

            with pytest.raises(DocumentVectorsError):
                materialize_document_vectors(context=ctx)
            # Stale record survived (no wipe ran), and no new
            # records were upserted (only the stale one is present).
            assert list(fake_vector_store.records.keys()) == [stale_id]
        finally:
            document_vectors_module._embedder = None
