"""Focused tests for batch document ingestion."""

from __future__ import annotations

import asyncio

import pytest
from sqlmodel import Session, select

import backend.core.ingestion.pipeline as pipeline_module
from backend.core.embeddings.base import EmbeddingProvider
from backend.core.ingestion.pipeline import IngestionPipeline
from backend.core.ingestion.unstructured_pipeline import Chunk, Element, PartitionResult
from backend.core.vectors.base import VectorRecord, VectorStore
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.projects.projects import Project
from backend.modules.object_storage.local import LocalFilesystemBackend

pytestmark = pytest.mark.unit


class _FakeBatchEmbedder(EmbeddingProvider):
    def dimension(self) -> int:
        return 4

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        return [[float(len(text)) for _ in range(4)] for text in texts]

    async def embed_query(self, query: str) -> list[float]:
        return [float(len(query)) for _ in range(4)]

    def supports_batch(self) -> bool:
        return True

    async def submit_batch(self, texts: list[str], custom_ids: list[str]):
        assert texts
        assert len(texts) == len(custom_ids)
        self._last_custom_ids = list(custom_ids)

        class _Job:
            job_id = "batch-test"
            status = "complete"
            error = None

        return _Job()

    async def poll_batch(self, job):
        return job

    async def retrieve_batch_results(self, _job) -> dict[str, list[float]]:
        return {custom_id: [1.0, 2.0, 3.0, 4.0] for custom_id in self._last_custom_ids}


class _FakeVectorStore(VectorStore):
    def __init__(self) -> None:
        self.records: dict[str, VectorRecord] = {}

    async def upsert(self, records: list[VectorRecord]) -> int:
        for record in records:
            self.records[record.id] = record
        return len(records)

    async def search(self, query_vector, top_k=10, filter_metadata=None):
        return []

    async def delete(self, ids: list[str]) -> int:
        removed = 0
        for vector_id in ids:
            if self.records.pop(vector_id, None) is not None:
                removed += 1
        return removed

    async def delete_by_metadata(self, filter_metadata: dict) -> int:
        return 0

    async def ensure_collection(self, name: str, dimension: int) -> None:
        return None


def _make_pipeline(
    db_session: Session,
    tmp_path,
    vectors: _FakeVectorStore,
) -> IngestionPipeline:
    class _CtxYielder:
        def __enter__(self) -> Session:
            return db_session

        def __exit__(self, exc_type, exc_value, traceback) -> None:
            if exc_type is not None:
                db_session.rollback()
            else:
                db_session.expire_all()

    return IngestionPipeline(
        embedder=_FakeBatchEmbedder(),
        vectors=vectors,
        session_factory=lambda: _CtxYielder(),
        object_storage=LocalFilesystemBackend(tmp_path),
    )


def test_batch_ingest_persists_document_chunks_and_vectors(
    db_session: Session,
    project: Project,
    tmp_path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    vectors = _FakeVectorStore()
    pipeline = _make_pipeline(db_session, tmp_path, vectors)
    partitioned = PartitionResult(
        elements=[
            Element(
                element_id="el-1",
                index=0,
                element_type="NarrativeText",
                text="Batch ingestion keeps structure.",
                text_as_html=None,
                parent_element_id=None,
                section_path=[],
                page_number=None,
                metadata_json={},
            )
        ],
        chunks=[
            Chunk(
                text="Batch ingestion keeps structure.",
                index=0,
                token_count=5,
                metadata_json={"element_ids": ["el-1"]},
            )
        ],
        metadata_json={"element_count": 1},
    )
    monkeypatch.setattr(pipeline_module, "partition_document", lambda *_args: partitioned)

    result = asyncio.run(
        pipeline.process_files_batch(
            [
                {
                    "filename": "batch.txt",
                    "data": b"batch source bytes long enough for tests",
                    "mime_type": "text/plain",
                }
            ],
            project.id,
            poll_interval=0,
        )
    )

    assert result.processed == 1
    assert result.failed == 0
    assert len(vectors.records) == 1
    doc = db_session.get(Document, result.results[0].document_id)
    assert doc is not None
    assert doc.processing_status == "complete"
    assert doc.original_blob_key == f"documents/{project.id}/{doc.id}.bin"
    chunk = db_session.exec(select(DocumentChunk).where(DocumentChunk.document_id == doc.id)).one()
    assert chunk.content == "Batch ingestion keeps structure."
