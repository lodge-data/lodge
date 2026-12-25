"""HTTP-level tests for the deferred (fast-ack) document upload path.

Heavy documents must not be partitioned/chunked/embedded on the request
thread: a measured 2.1 MB docx takes ~17 s to partition into 13,570
chunks and then minutes of sequential embedding calls, which times out
the frontend and blocks a single-worker dev server. Pins the contract
of ``POST /documents/upload``:

- documents over ``INLINE_PROCESSING_MAX_BYTES`` return immediately
  with ``status="pending"`` + a Document row (processing_status
  "pending", source blob persisted), bytes staged in Redis, and the
  existing ``process_upload`` dramatiq actor enqueued;
- the worker runner picks up the staged job and completes the same
  Document (the tracker must reprocess "pending" docs, not skip them);
- unchanged content short-circuits without enqueuing a job;
- small files keep the synchronous inline path byte-for-byte.
"""

from __future__ import annotations

import asyncio
import io
import os
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.api.documents import upload as upload_module
from backend.core.embeddings.base import EmbeddingProvider
from backend.core.ingestion import pipeline_registry
from backend.core.ingestion.pipeline import IngestionPipeline
from backend.core.ingestion.tracker import compute_hash, record_processed
from backend.core.vectors.base import VectorRecord, VectorStore
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.documents.documents import Document, DocumentChunk
from backend.models.projects.projects import Project
from backend.modules.object_storage import get_object_storage

pytestmark = pytest.mark.integration

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

# Long enough to clear the structured partitioner's quality floor.
_DOC_BODY = (
    "Lorem ipsum dolor sit amet, consectetur adipiscing elit. Sed do "
    "eiusmod tempor incididunt ut labore et dolore magna aliqua. Ut "
    "enim ad minim veniam, quis nostrud exercitation ullamco laboris "
    "nisi ut aliquip ex ea commodo consequat duis aute irure dolor."
)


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


@pytest.fixture
def ingestion_pipeline(session_factory, monkeypatch: pytest.MonkeyPatch) -> IngestionPipeline:
    """Install a real IngestionPipeline (fake embedder/vectors, real
    object storage + partitioner) as the process-global upload
    pipeline, mirroring app_lifespan's wiring."""
    pipeline = IngestionPipeline(
        embedder=_FakeEmbedder(),
        vectors=_FakeVectorStore(),
        session_factory=session_factory,
        object_storage=get_object_storage(),
    )
    monkeypatch.setattr(pipeline_registry, "_pipeline", pipeline)
    return pipeline


@pytest.fixture
def stub_process_upload_send(monkeypatch: pytest.MonkeyPatch) -> list[dict]:
    """Capture ``process_upload.send`` kwargs instead of enqueuing to a
    real broker, same pattern as the datatable async-upload tests."""
    from backend.workers.ingest import process_upload

    sent: list[dict] = []
    monkeypatch.setattr(process_upload, "send", lambda **kwargs: sent.append(kwargs))
    return sent


def _multi_table_docx(num_tables: int, *, random_cells: bool) -> bytes:
    """Build a multi-table docx in-memory.

    ``random_cells=True`` fills cells with random hex so the zip
    container stays incompressible — needed to genuinely exceed the
    1 MiB deferral threshold. ``random_cells=False`` uses readable
    sentences so the real partitioner produces quality-passing chunks
    for worker-completion assertions.
    """
    from docx import Document as DocxDocument

    doc = DocxDocument()
    doc.add_paragraph(_DOC_BODY)
    for table_index in range(num_tables):
        table = doc.add_table(rows=6, cols=4)
        for row_index, row in enumerate(table.rows):
            for cell_index, cell in enumerate(row.cells):
                if random_cells:
                    cell.text = os.urandom(64).hex()
                else:
                    cell.text = (
                        f"Table {table_index} row {row_index} column {cell_index}: "
                        "quarterly revenue grew steadily across the region."
                    )
    buffer = io.BytesIO()
    doc.save(buffer)
    return buffer.getvalue()


def _upload(client: TestClient, project_id: uuid.UUID, data: bytes, filename: str):
    return client.post(
        "/api/documents/upload",
        files={"file": (filename, io.BytesIO(data), DOCX_MIME)},
        data={"project_id": str(project_id)},
    )


def _project_jobs(session: Session, project_id: uuid.UUID) -> list[IngestionJob]:
    return list(
        session.exec(select(IngestionJob).where(col(IngestionJob.project_id) == project_id)).all()
    )


class TestDeferredUploadFastAck:
    def test_heavy_docx_fast_acks_without_inline_processing(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        redis_client,
        ingestion_pipeline: IngestionPipeline,
        stub_process_upload_send: list[dict],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A >1 MiB multi-table docx must return immediately with a
        pending Document + staged job — the inline pipeline must never
        run on the request thread."""

        async def _must_not_run(**_kwargs):
            raise AssertionError("inline process_file must not run for heavy uploads")

        monkeypatch.setattr(ingestion_pipeline, "process_file", _must_not_run)

        data = _multi_table_docx(600, random_cells=True)
        assert len(data) > upload_module.INLINE_PROCESSING_MAX_BYTES

        res = _upload(admin_client, project.id, data, "heavy_tables.docx")

        assert res.status_code == 200, res.text
        body = res.json()
        assert body["status"] == "pending"
        assert body["asset_kind"] == "document"
        assert body["chunk_count"] == 0
        assert body["error"] is None
        document_id = uuid.UUID(body["document_id"])
        job_id = uuid.UUID(body["job_id"])

        document = db_session.get(Document, document_id)
        assert document is not None
        assert document.processing_status == "pending"
        assert document.project_id == project.id
        # Source blob must already be durable before the fast-ack
        # returns — the worker (and any future re-extract) reads it.
        assert document.original_blob_key
        assert get_object_storage().get(document.original_blob_key) == data

        job = db_session.get(IngestionJob, job_id)
        assert job is not None
        assert job.job_type == "upload"
        assert job.status == "pending"
        assert job.project_id == project.id

        staging_key = f"upload:{job_id}"
        assert redis_client.get(staging_key) == data
        ttl = redis_client.ttl(staging_key)
        assert 0 < ttl <= 3600

        assert stub_process_upload_send == [
            {
                "job_id": str(job_id),
                "staging_key": staging_key,
                "filename": "heavy_tables.docx",
                "mime_type": DOCX_MIME,
                "project_branch_id": None,
            }
        ]

    def test_unchanged_content_skips_without_enqueue(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        session_factory,
        redis_client,
        ingestion_pipeline: IngestionPipeline,
        stub_process_upload_send: list[dict],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Re-uploading bytes already ingested to completion must
        dedup at the API instead of staging a redundant worker job."""
        monkeypatch.setattr(upload_module, "INLINE_PROCESSING_MAX_BYTES", 10_000)
        data = _multi_table_docx(12, random_cells=False)
        assert len(data) > 10_000

        with session_factory() as session:
            existing = record_processed(
                session,
                source_path="dedup_tables.docx",
                title="dedup_tables.docx",
                mime_type=DOCX_MIME,
                project_id=project.id,
                content_hash=compute_hash(data),
                chunk_count=5,
                processing_status="complete",
                snapshot_on_complete=False,
            )
            existing_id = existing.id

        res = _upload(admin_client, project.id, data, "dedup_tables.docx")

        assert res.status_code == 200, res.text
        body = res.json()
        assert body["status"] == "skipped"
        assert body["document_id"] == str(existing_id)
        assert body["job_id"] is None
        assert stub_process_upload_send == []
        assert _project_jobs(db_session, project.id) == []


class TestDeferredUploadWorkerCompletion:
    def test_worker_runner_completes_staged_pending_document(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        session_factory,
        redis_client,
        ingestion_pipeline: IngestionPipeline,
        stub_process_upload_send: list[dict],
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """End-to-end deferred flow: fast-ack stages the document as
        "pending", then the existing worker runner consumes the staged
        bytes and completes the same Document — proving the tracker
        reprocesses staged-pending docs instead of skipping them as
        "content unchanged"."""
        import backend.workers.runtime as worker_runtime
        from backend.workers.documents.upload_processing import run_document_upload

        monkeypatch.setattr(upload_module, "INLINE_PROCESSING_MAX_BYTES", 10_000)
        data = _multi_table_docx(12, random_cells=False)
        assert len(data) > 10_000

        res = _upload(admin_client, project.id, data, "worker_tables.docx")
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["status"] == "pending"
        document_id = uuid.UUID(body["document_id"])
        job_id = uuid.UUID(body["job_id"])
        staging_key = f"upload:{job_id}"

        announcements: list[tuple] = []
        loop = asyncio.new_event_loop()
        try:
            run_document_upload(
                str(job_id),
                staging_key,
                "worker_tables.docx",
                DOCX_MIME,
                refresh_settings=lambda: None,
                get_session=session_factory,
                load_staging=lambda key: worker_runtime.load_staging(
                    key, redis_factory=lambda: redis_client
                ),
                update_job=lambda jid, **kwargs: worker_runtime.update_job(
                    jid, session_factory=session_factory, **kwargs
                ),
                get_pipeline=lambda: ingestion_pipeline,
                get_loop=lambda: loop,
                announce_documents_ingested=lambda *args, **kwargs: announcements.append(
                    (args, kwargs)
                ),
            )
        finally:
            loop.close()

        db_session.expire_all()
        document = db_session.get(Document, document_id)
        assert document is not None
        assert document.processing_status == "complete"
        assert document.chunk_count > 0
        chunk_rows = db_session.exec(
            select(DocumentChunk).where(col(DocumentChunk.document_id) == document_id)
        ).all()
        assert len(chunk_rows) == document.chunk_count

        job = db_session.get(IngestionJob, job_id)
        assert job is not None
        assert job.status == "complete"
        assert job.processed_files == 1
        assert job.result_details["document_id"] == str(document_id)

        # Staged bytes are single-use: the worker deletes the key.
        assert redis_client.get(staging_key) is None
        # Embeddings landed in the vector store.
        assert len(ingestion_pipeline.vectors.records) == document.chunk_count
        # Downstream ingestion events fired for the completed doc.
        assert announcements
        assert announcements[0][1]["document_ids"] == [document_id]


class TestInlinePathUnchanged:
    def test_small_document_processes_synchronously(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        redis_client,
        ingestion_pipeline: IngestionPipeline,
        stub_process_upload_send: list[dict],
    ) -> None:
        """Small files keep the existing inline UX: fully processed in
        the response, no job row, no staging, no actor enqueue."""
        data = _multi_table_docx(1, random_cells=False)
        assert len(data) <= upload_module.INLINE_PROCESSING_MAX_BYTES

        res = _upload(admin_client, project.id, data, "small_table.docx")

        assert res.status_code == 200, res.text
        body = res.json()
        assert body["status"] == "processed"
        assert body["chunk_count"] > 0
        assert body["job_id"] is None
        document = db_session.get(Document, uuid.UUID(body["document_id"]))
        assert document is not None
        assert document.processing_status == "complete"

        assert stub_process_upload_send == []
        assert _project_jobs(db_session, project.id) == []
