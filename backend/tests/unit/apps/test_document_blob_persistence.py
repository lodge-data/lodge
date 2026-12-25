"""Tests for document original-blob persistence.

Pins:
- ``IngestionPipeline.process_file`` writes the original bytes to
  the configured object-storage backend and stamps
  ``Document.original_blob_key`` on the row.
- The blob key follows the deterministic
  ``documents/{project_id}/{document_id}.bin`` shape so the
  follow-on PR (chunker cutover) can derive the read path.
- The blob is byte-identical to the input (round-trip).
- Backend write failures are terminal for new file-shaped ingests:
  the pipeline marks the Document failed and does not claim processing
  succeeded without source bytes.
- Legacy rows that already have NULL blobs remain supported by the
  downstream rematerialize fallback; new ingest no longer creates them.
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Optional

import pytest
from sqlmodel import Session, select

import backend.core.ingestion.pipeline as pipeline_module
from backend.core.embeddings.base import EmbeddingProvider
from backend.core.ingestion.pipeline import IngestionPipeline
from backend.core.ingestion.unstructured_pipeline import Chunk, Element, PartitionResult
from backend.core.vectors.base import VectorRecord, VectorStore
from backend.models.documents.documents import Document, DocumentChunk, DocumentElement
from backend.models.projects.projects import Project
from backend.modules.object_storage.base import (
    ObjectNotFoundError,
    ObjectStorageBackend,
)
from backend.modules.object_storage.local import LocalFilesystemBackend

pytestmark = pytest.mark.unit


# ---------------------------------------------------------------------
# Fakes for the embedder + vector store. The pipeline normally drives
# OpenAI + pgvector; the tests in this module care about the blob
# write, so we stub both with deterministic local-only impls.
# ---------------------------------------------------------------------


class _FakeEmbedder(EmbeddingProvider):
    def dimension(self) -> int:
        return 4

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [[float(len(t)) for _ in range(4)] for t in texts]

    async def embed_query(self, query: str) -> list[float]:
        return [float(len(query)) for _ in range(4)]

    def supports_batch(self) -> bool:
        return False


class _FakeVectorStore(VectorStore):
    def __init__(self) -> None:
        self.records: dict[str, VectorRecord] = {}

    async def upsert(self, records: list[VectorRecord]) -> int:
        for r in records:
            self.records[r.id] = r
        return len(records)

    async def search(self, query_vector, top_k=10, filter_metadata=None):
        return []  # not exercised here

    async def delete(self, ids: list[str]) -> int:
        n = 0
        for vid in ids:
            if self.records.pop(vid, None) is not None:
                n += 1
        return n

    async def delete_by_metadata(self, filter_metadata: dict) -> int:
        return 0  # not exercised

    async def ensure_collection(self, name: str, dimension: int) -> None:
        return None


class _FailingBackend(LocalFilesystemBackend):
    """``put`` raises; everything else delegates."""

    def put(self, key, data, *, content_type=None):  # type: ignore[override]
        raise RuntimeError("simulated backend outage")


def _make_pipeline(
    db_session: Session,
    object_storage: Optional[ObjectStorageBackend],
) -> IngestionPipeline:
    """Construct a pipeline that uses the test session for every
    ``session_factory()`` call. The fixture-bound session lives
    long enough for the test to inspect rows after process_file
    commits."""

    class _CtxYielder:
        def __enter__(self) -> Session:
            return db_session

        def __exit__(self, exc_type, exc_value, traceback) -> None:
            # Mirror real session-factory semantics: rollback on
            # exception, expire-all on clean exit, so a test that
            # calls process_file twice doesn't see uncommitted
            # state from the first call leak into the second.
            if exc_type is not None:
                db_session.rollback()
            else:
                db_session.expire_all()

    def _factory():
        return _CtxYielder()

    return IngestionPipeline(
        embedder=_FakeEmbedder(),
        vectors=_FakeVectorStore(),
        session_factory=_factory,
        object_storage=object_storage,
    )


def _seed_text() -> bytes:
    # Long enough to clear the structured partitioner's 80-char floor.
    return (
        "Lorem ipsum dolor sit amet, consectetur adipiscing elit. Sed do "
        "eiusmod tempor incididunt ut labore et dolore magna aliqua. Ut "
        "enim ad minim veniam, quis nostrud exercitation ullamco laboris."
    ).encode("utf-8")


# ---------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------


class TestBlobPersistedOnIngest:
    def test_blob_written_and_key_stamped(
        self,
        db_session: Session,
        project: Project,
        tmp_path,
    ) -> None:
        """Happy path: pipeline configured with a LocalFilesystemBackend
        writes the original bytes + stamps ``original_blob_key`` on
        the resulting Document row."""
        backend = LocalFilesystemBackend(tmp_path)
        pipeline = _make_pipeline(db_session, backend)
        data = _seed_text()

        result = asyncio.run(
            pipeline.process_file(
                filename="probe.txt",
                data=data,
                mime_type="text/plain",
                project_id=project.id,
            )
        )
        assert result.status == "processed"
        assert result.document_id is not None

        # Fetch the doc and assert the key was stamped.
        doc = db_session.get(Document, result.document_id)
        assert doc is not None
        expected_key = f"documents/{project.id}/{result.document_id}.bin"
        assert doc.original_blob_key == expected_key

        # Round-trip: the bytes the backend stored match what we
        # passed in. This is the contract the chunker-cutover PR
        # will rely on.
        assert backend.get(expected_key) == data

    def test_structured_elements_and_chunk_metadata_are_persisted(
        self,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """The pipeline stores Unstructured element hierarchy instead
        of flattening everything into chunk text only."""
        backend = LocalFilesystemBackend(tmp_path)
        pipeline = _make_pipeline(db_session, backend)
        partitioned = PartitionResult(
            elements=[
                Element(
                    element_id="el-title",
                    index=0,
                    element_type="Title",
                    text="Methods",
                    text_as_html=None,
                    parent_element_id=None,
                    section_path=["Methods"],
                    page_number=2,
                    metadata_json={"category_depth": 0},
                ),
                Element(
                    element_id="el-body",
                    index=1,
                    element_type="NarrativeText",
                    text="Participants were enrolled under a public protocol.",
                    text_as_html=None,
                    parent_element_id="el-title",
                    section_path=["Methods"],
                    page_number=2,
                    metadata_json={},
                ),
            ],
            chunks=[
                Chunk(
                    text="Methods\n\nParticipants were enrolled under a public protocol.",
                    index=0,
                    token_count=12,
                    metadata_json={
                        "chunking_strategy": "by_title",
                        "section_path": ["Methods"],
                        "element_ids": ["el-title", "el-body"],
                        "element_indexes": [0, 1],
                        "element_types": ["Title", "NarrativeText"],
                        "page_numbers": [2],
                    },
                )
            ],
            metadata_json={
                "structure_summary": {
                    "parser": "unstructured",
                    "element_count": 2,
                    "chunk_count": 1,
                    "element_type_counts": {"Title": 1, "NarrativeText": 1},
                    "page_count": 1,
                    "pages": [2],
                    "table_count": 0,
                    "outline": [{"title": "Methods", "section_path": ["Methods"]}],
                    "outline_truncated": False,
                }
            },
        )
        monkeypatch.setattr(
            pipeline_module,
            "partition_document",
            lambda data, mime_type, filename: partitioned,
        )

        result = asyncio.run(
            pipeline.process_file(
                filename="structured.txt",
                data=_seed_text(),
                mime_type="text/plain",
                project_id=project.id,
            )
        )

        assert result.status == "processed"
        doc = db_session.get(Document, result.document_id)
        assert doc is not None
        assert doc.extra_metadata["structure"]["element_count"] == 2
        elements = db_session.exec(
            select(DocumentElement)
            .where(DocumentElement.document_id == doc.id)
            .order_by(DocumentElement.element_index)
        ).all()
        assert [element.element_type for element in elements] == ["Title", "NarrativeText"]
        assert elements[1].section_path == ["Methods"]
        chunks = db_session.exec(
            select(DocumentChunk).where(DocumentChunk.document_id == doc.id)
        ).all()
        assert len(chunks) == 1
        assert chunks[0].metadata_json["element_ids"] == ["el-title", "el-body"]
        assert chunks[0].metadata_json["section_path"] == ["Methods"]
        stored_vector = next(iter(pipeline.vectors.records.values()))
        assert stored_vector.metadata["element_types"] == ["Title", "NarrativeText"]

    def test_no_backend_fails_new_ingest(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """New file-shaped ingests cannot complete without source bytes."""
        pipeline = _make_pipeline(db_session, object_storage=None)
        result = asyncio.run(
            pipeline.process_file(
                filename="legacy.txt",
                data=_seed_text(),
                mime_type="text/plain",
                project_id=project.id,
            )
        )
        assert result.status == "failed"
        assert result.error == "source_blob_persistence_failed"
        doc = db_session.get(Document, result.document_id)
        assert doc is not None
        assert doc.processing_status == "failed"
        assert doc.processing_error == "source_blob_persistence_failed"
        assert doc.original_blob_key is None

    def test_extraction_failure_still_persists_original_blob(
        self,
        db_session: Session,
        project: Project,
        tmp_path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Original-file viewing must survive extraction failures.

        PDFs can fail text partitioning in a deployment missing optional
        parser dependencies; the original bytes still need to be available
        through the document viewer and future rematerialization paths.
        """
        backend = LocalFilesystemBackend(tmp_path)
        pipeline = _make_pipeline(db_session, backend)
        data = b"%PDF-1.7\nraw paper bytes\n%%EOF"
        monkeypatch.setattr(
            pipeline_module,
            "partition_document",
            lambda data, mime_type, filename: None,
        )

        result = asyncio.run(
            pipeline.process_file(
                filename="paper.pdf",
                data=data,
                mime_type="application/pdf",
                project_id=project.id,
            )
        )

        assert result.status == "failed"
        assert result.error == "extraction_failed"
        doc = db_session.exec(select(Document).where(Document.source_path == "paper.pdf")).one()
        expected_key = f"documents/{project.id}/{doc.id}.bin"
        assert doc.processing_status == "failed"
        assert doc.processing_error == "extraction_failed"
        assert doc.original_blob_key == expected_key
        assert backend.get(expected_key) == data

    def test_backend_failure_fails_new_ingest(
        self,
        db_session: Session,
        project: Project,
        tmp_path,
        caplog,
    ) -> None:
        """If the backend.put() raises (S3 outage, disk full,
        misconfigured root), ingestion fails instead of producing a
        processed row without source bytes."""
        backend = _FailingBackend(tmp_path)
        pipeline = _make_pipeline(db_session, backend)
        with caplog.at_level("WARNING"):
            result = asyncio.run(
                pipeline.process_file(
                    filename="probe.txt",
                    data=_seed_text(),
                    mime_type="text/plain",
                    project_id=project.id,
                )
            )
        assert result.status == "failed"
        assert result.error == "source_blob_persistence_failed"
        doc = db_session.get(Document, result.document_id)
        assert doc is not None
        assert doc.processing_status == "failed"
        assert doc.processing_error == "source_blob_persistence_failed"
        assert doc.original_blob_key is None
        # Warning was logged.
        assert any("Failed to persist source blob" in record.message for record in caplog.records)


class TestKeyDeterminism:
    def test_key_format_uses_project_and_document_uuid(
        self,
        db_session: Session,
        project: Project,
        tmp_path,
    ) -> None:
        """Pin the key format. The follow-on chunker-cutover PR
        will derive the read key from ``project_id`` + ``doc_id``;
        if this format ever changes, both write + read sites need
        to update together. Failing here forces the discussion."""
        backend = LocalFilesystemBackend(tmp_path)
        pipeline = _make_pipeline(db_session, backend)
        result = asyncio.run(
            pipeline.process_file(
                filename="probe.txt",
                data=_seed_text(),
                mime_type="text/plain",
                project_id=project.id,
            )
        )
        doc = db_session.get(Document, result.document_id)
        assert doc.original_blob_key is not None
        # Format: documents/<project_uuid>/<doc_uuid>.bin
        parts = doc.original_blob_key.split("/")
        assert parts[0] == "documents"
        assert uuid.UUID(parts[1]) == project.id
        assert parts[2] == f"{result.document_id}.bin"


class TestBlobCleanupHelper:
    """Pin the shared ``purge_blob_keys`` helper used by retention
    + project-delete. The PHI-compliance contract is: every site
    that hard-deletes a Document row must also clean its blob
    via this helper."""

    def test_purge_blob_keys_filters_falsy_entries(
        self,
        tmp_path,
        monkeypatch,
    ) -> None:
        """A SQL projection of ``original_blob_key`` returns ``None``
        for legacy rows. The helper must skip those without
        contacting the backend (saves an extra round-trip per
        legacy row in a large purge sweep)."""
        import backend.modules.object_storage.cleanup as cleanup_mod
        import backend.modules.object_storage.factory as factory_mod

        backend = LocalFilesystemBackend(tmp_path)
        # cleanup_mod imports get_object_storage lazily inside the
        # function body, so we patch the source module — patching
        # cleanup_mod itself wouldn't intercept the late binding.
        monkeypatch.setattr(factory_mod, "get_object_storage", lambda: backend)
        # Reference cleanup_mod so the patched name stays in scope.
        assert cleanup_mod is not None

        backend.put("documents/p/a.bin", b"a-bytes")
        backend.put("documents/p/b.bin", b"b-bytes")

        deleted = cleanup_mod.purge_blob_keys(["documents/p/a.bin", None, "", "documents/p/b.bin"])
        assert deleted == 2
        assert not backend.exists("documents/p/a.bin")
        assert not backend.exists("documents/p/b.bin")

    def test_purge_blob_keys_tolerates_missing_keys(
        self,
        tmp_path,
        monkeypatch,
    ) -> None:
        """A key already gone (e.g., manual cleanup) shouldn't
        throw — the helper logs and continues. Pin the contract:
        the loop must not bail on the first missing key, otherwise
        a single stale entry blocks the whole sweep."""
        import backend.modules.object_storage.cleanup as cleanup_mod
        import backend.modules.object_storage.factory as factory_mod

        backend = LocalFilesystemBackend(tmp_path)
        monkeypatch.setattr(factory_mod, "get_object_storage", lambda: backend)
        assert cleanup_mod is not None

        # local backend.delete is idempotent — the test confirms
        # the helper completes without raising.
        result = cleanup_mod.purge_blob_keys(["documents/never/existed.bin"])
        # local backend's delete is a no-op-on-missing → counts as
        # success, which is the right semantic (the goal is "key
        # gone after the call"; whether it was there to begin with
        # is incidental).
        assert result == 1


class TestRecordedBlobIsRetrievable:
    def test_legacy_doc_without_blob_key_does_not_break_get(
        self,
        db_session: Session,
        tmp_path,
    ) -> None:
        """Sanity: a backend with no key for some document raises
        ObjectNotFoundError on read. The follow-on PR's chunker
        cutover must catch this case and fall back to the
        join+rechunk path. Pin the exception class so the cutover
        knows what to except."""
        backend = LocalFilesystemBackend(tmp_path)
        with pytest.raises(ObjectNotFoundError):
            backend.get("documents/missing-project/missing-doc.bin")
