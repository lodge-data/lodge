"""
Document ingestion pipeline orchestrator.

Coordinates extraction, chunking, embedding, and vector storage for incoming
files.
"""

import asyncio
import functools
import uuid
from typing import TYPE_CHECKING, Callable, Optional

from sqlmodel import Session

from backend.core.embeddings.base import EmbeddingProvider
from backend.core.ingestion.batch_fallback import process_files_inline_fallback
from backend.core.ingestion.batch_pipeline import process_files_batch_impl
from backend.core.ingestion.inline_file_pipeline import process_file_inline
from backend.core.ingestion.pdf_fallback import chunk_page_elements
from backend.core.ingestion.results import ProcessResult, SyncResult
from backend.core.ingestion.unstructured_pipeline import count_tokens, partition_document
from backend.core.vectors.base import VectorStore
from backend.core.vectors.collections import DOCUMENT_VECTOR_COLLECTION, document_vector_store

if TYPE_CHECKING:
    from backend.modules.object_storage.base import ObjectStorageBackend


async def _collection_ready() -> None:
    """The document collection is created before a file is processed."""


class IngestionPipeline:
    """End-to-end file ingestion: extract -> chunk -> embed -> store."""

    def __init__(
        self,
        embedder: EmbeddingProvider | None,
        vectors: VectorStore | None,
        session_factory: Callable[[], Session],
        object_storage: Optional["ObjectStorageBackend"] = None,
    ):
        self.embedder = embedder
        self.vectors = vectors
        self.session_factory = session_factory
        # New file-shaped ingests require a source blob. ``None`` is
        # accepted at construction so workers can surface a retryable
        # per-file failure instead of crashing during startup.
        self.object_storage = object_storage
        self._ready_dimensions: set[int] = set()
        self._collection_lock = asyncio.Lock()

    async def _document_vectors(self) -> VectorStore | None:
        """This call's tenant's document collection, created if needed.

        None while the tenant has no search model: the document is kept and
        waits ``pending_embedding``. Resolved per call, so a model connected
        after this pipeline was built is used at once.
        """
        if self.embedder is None or self.vectors is None:
            return None
        dimension = await self.embedder.available_dimension()
        if dimension is None:
            return None
        vectors = document_vector_store(self.vectors, dimension)
        if dimension not in self._ready_dimensions:
            async with self._collection_lock:
                if dimension not in self._ready_dimensions:
                    await vectors.ensure_collection(DOCUMENT_VECTOR_COLLECTION, dimension)
                    self._ready_dimensions.add(dimension)
        return vectors

    async def process_file(
        self,
        filename: str,
        data: bytes,
        mime_type: str,
        project_id: uuid.UUID,
        connector_config_id: Optional[uuid.UUID] = None,
        title: Optional[str] = None,
        extra_metadata: Optional[dict] = None,
        document_extraction: Optional[dict] = None,
        should_cancel: Optional[Callable[[], bool]] = None,
        on_extraction_progress: Optional[Callable[[dict], None]] = None,
        on_progress: Optional[Callable[[dict], None]] = None,
    ) -> ProcessResult:
        return await self._process_file(
            await self._document_vectors(),
            filename=filename,
            data=data,
            mime_type=mime_type,
            project_id=project_id,
            connector_config_id=connector_config_id,
            title=title,
            extra_metadata=extra_metadata,
            document_extraction=document_extraction,
            should_cancel=should_cancel,
            on_extraction_progress=on_extraction_progress,
            on_progress=on_progress,
        )

    async def _process_file(self, vectors: VectorStore | None, **file) -> ProcessResult:
        """``process_file`` with the collection already resolved; None waits for a model."""
        return await process_file_inline(
            ensure_collection=_collection_ready,
            embedder=self.embedder if vectors is not None else None,
            vectors=vectors,
            session_factory=self.session_factory,
            object_storage=self.object_storage,
            partition_document_func=partition_document,
            count_tokens_func=count_tokens,
            chunk_page_elements_func=chunk_page_elements,
            **file,
        )

    # ------------------------------------------------------------------
    # Batch mode: extract+chunk all files first, then batch embed, then
    # bulk upsert. Uses the OpenAI Batch API (50% cheaper, async).
    # ------------------------------------------------------------------

    async def process_files_batch(
        self,
        files: list[dict],
        project_id: uuid.UUID,
        poll_interval: int = 30,
        on_progress: Optional[Callable[[str, int, int], None]] = None,
        ops: Optional["PipelineOps"] = None,  # noqa: F821
    ) -> SyncResult:
        """Process multiple files using batch embedding.

        Args:
            files: list of {"filename": str, "data": bytes, "mime_type": str}
            project_id: target project
            poll_interval: seconds between batch status polls
            on_progress: callback(phase, current, total) for status updates

        Pipeline stages:

        1. Extract + chunk all files.
        2. Submit all chunks as one batch embedding job.
        3. Poll until complete.
        4. Upsert all vectors + create DB records.
        """
        vectors = await self._document_vectors()
        if vectors is None or self.embedder is None:
            # Each file is kept and waits pending_embedding, one at a time.
            return await process_files_inline_fallback(
                files=files,
                project_id=project_id,
                process_file=functools.partial(self._process_file, None),
                ops=ops,
            )
        return await process_files_batch_impl(
            files=files,
            project_id=project_id,
            poll_interval=poll_interval,
            on_progress=on_progress,
            ops=ops,
            ensure_collection=_collection_ready,
            embedder=self.embedder,
            vectors=vectors,
            session_factory=self.session_factory,
            object_storage=self.object_storage,
            partition_document_func=partition_document,
            process_file=functools.partial(self._process_file, vectors),
        )
