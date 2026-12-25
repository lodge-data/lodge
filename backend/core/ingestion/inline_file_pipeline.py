"""Inline file ingestion implementation for :class:`IngestionPipeline`."""

import logging
import uuid
from collections.abc import Callable
from typing import Any

from sqlmodel import select

from backend.config import settings
from backend.core.files import create_file_asset
from backend.core.ingestion.categories import classify
from backend.core.ingestion.codex_pdf_extraction import (
    CodexVisionExtractionCancelled,
    CodexVisionExtractionError,
    codex_vision_policy,
    partition_pdf_with_codex_vision,
)
from backend.core.ingestion.document_persistence import (
    document_metadata,
    replace_document_structure,
    snapshot_document_best_effort,
    stage_source_document_with_blob,
)
from backend.core.ingestion.pdf_fallback import is_pdf
from backend.core.ingestion.results import IngestionCancelled, ProcessResult
from backend.core.ingestion.tracker import (
    compute_hash,
    find_existing,
    needs_processing,
    record_processed,
)
from backend.core.vectors.base import VectorRecord
from backend.models.documents.documents import DocumentChunk
from backend.models.projects.projects import get_project_tenant_id
from backend.modules.assets import AssetKind

logger = logging.getLogger(__name__)


async def process_file_inline(
    *,
    ensure_collection,
    embedder,
    vectors,
    session_factory,
    object_storage,
    partition_document_func,
    count_tokens_func,
    chunk_page_elements_func,
    filename: str,
    data: bytes,
    mime_type: str,
    project_id: uuid.UUID,
    connector_config_id: uuid.UUID | None = None,
    title: str | None = None,
    extra_metadata: dict | None = None,
    document_extraction: dict | None = None,
    should_cancel: Callable[[], bool] | None = None,
    on_extraction_progress: Callable[[dict[str, Any]], None] | None = None,
    on_progress: Callable[[dict[str, Any]], None] | None = None,
) -> ProcessResult:
    """Ingest a single file from raw bytes.

    `filename` is used as the **source_path** (the stable identifier
    for dedup); `title` is the human-readable display name. They differ
    for connector files where the path is a stable provider ID and the
    title is the file name. When `title` is None it defaults to
    `filename` (back-compat for direct upload paths).

    Steps:
      1. Compute content hash and check tracker
      2. Extract text
      3. Chunk text
      4. Embed chunks in batches
      5. Delete old chunks, upsert new ones, update tracker (one transaction)
    """

    def progress(label: str, **details: Any) -> None:
        if should_cancel and should_cancel():
            raise IngestionCancelled("Document processing cancelled")
        if on_progress:
            on_progress({"phase_label": label, **details})

    progress("Preparing document")
    content_hash = compute_hash(data)
    display_title = title or filename
    data_category = classify(mime_type, filename)

    if data_category != "documents":
        with session_factory() as session:
            tenant_id = get_project_tenant_id(session, project_id)
            file_asset = create_file_asset(
                session,
                project_id=project_id,
                tenant_id=tenant_id,
                created_by=None,
                data=data,
                filename=display_title,
                content_type=mime_type,
                name=display_title,
                metadata={
                    **(extra_metadata or {}),
                    "source": "ingestion_upload",
                    "source_path": filename,
                    "data_category": data_category,
                    "content_hash": content_hash,
                    "connector_config_id": (
                        str(connector_config_id) if connector_config_id else None
                    ),
                },
                object_storage=object_storage,
            )
            file_id = file_asset.id
            session.commit()
        return ProcessResult(
            filename=filename,
            status="processed",
            asset_kind=AssetKind.FILE.value,
            file_id=file_id,
        )

    # 1. Check if processing is needed (single query)
    with session_factory() as session:
        should_process, existing = needs_processing(session, filename, project_id, content_hash)
        if not should_process:
            logger.info("Skipping %s -- content unchanged", filename)
            existing_id = existing.id if existing else None
            return ProcessResult(
                filename=filename,
                status="skipped",
                document_id=existing_id,
            )

    progress("Saving document source")
    staged_doc_id, blob_error = stage_source_document_with_blob(
        session_factory=session_factory,
        object_storage=object_storage,
        filename=filename,
        title=display_title,
        mime_type=mime_type,
        project_id=project_id,
        content_hash=content_hash,
        data=data,
        connector_config_id=connector_config_id,
        extra_metadata=extra_metadata,
    )
    if blob_error:
        return ProcessResult(
            filename=filename,
            status="failed",
            document_id=staged_doc_id,
            error=blob_error,
        )
    if embedder is None or vectors is None:
        with session_factory() as session:
            doc = record_processed(
                session,
                source_path=filename,
                title=display_title,
                mime_type=mime_type,
                project_id=project_id,
                content_hash=content_hash,
                chunk_count=0,
                processing_status="pending_embedding",
                processing_error="Embedding provider not configured",
                connector_config_id=connector_config_id,
                extra_metadata=extra_metadata,
                snapshot_on_complete=False,
            )
            doc_id = doc.id
            session.commit()
        return ProcessResult(
            filename=filename,
            status="skipped",
            document_id=doc_id,
            error="pending_embedding",
        )
    progress("Preparing search index")
    await ensure_collection()

    # 2-3. Partition + chunk in one pass (Unstructured.io). The
    # combined call replaces the old "extract to flat string,
    # then sliding-token-window chunk" pipeline. Returns None
    # on hard partition failure (corrupt input, library raised),
    # ``[]`` when partition succeeded but the document was empty
    # / quality-rejected / produced no usable chunks.
    partition_error: str | None = None
    vision_policy = codex_vision_policy(document_extraction)
    progress("Extracting document text")
    try:
        if vision_policy.enabled and is_pdf(mime_type, filename):
            if staged_doc_id is None:
                raise CodexVisionExtractionError("Staged document id is unavailable")
            partitioned = await partition_pdf_with_codex_vision(
                data,
                filename,
                document_id=staged_doc_id,
                session_factory=session_factory,
                policy=vision_policy,
                count_tokens=count_tokens_func,
                chunk_page_elements=chunk_page_elements_func,
                chunk_size_tokens=settings.chunk_size_tokens,
                chunk_overlap_tokens=settings.chunk_overlap_tokens,
                should_cancel=should_cancel,
                on_progress=on_extraction_progress,
            )
        else:
            partitioned = partition_document_func(data, mime_type, filename)
    except CodexVisionExtractionCancelled:
        raise
    except CodexVisionExtractionError as exc:
        logger.warning("Codex visual extraction failed for %s: %s", filename, exc)
        partitioned = None
        partition_error = f"codex_visual_extraction_failed: {type(exc).__name__}: {exc}"
    progress("Preparing extracted text")
    if partitioned is None or not partitioned.chunks:
        err_label = (
            "no_chunks" if partitioned is not None else partition_error or "extraction_failed"
        )
        hard_failure = partitioned is None
        with session_factory() as session:
            doc = record_processed(
                session,
                source_path=filename,
                title=display_title,
                mime_type=mime_type,
                project_id=project_id,
                content_hash=content_hash,
                chunk_count=0,
                processing_status="failed" if hard_failure else "skipped_permanent",
                processing_error=err_label,
                connector_config_id=connector_config_id,
                extra_metadata=document_metadata(
                    existing=existing.extra_metadata if existing else None,
                    partitioned=partitioned,
                    source_metadata=extra_metadata,
                ),
            )
            doc_id = doc.id
            session.commit()
        return ProcessResult(
            filename=filename,
            status="failed" if hard_failure else "skipped",
            document_id=doc_id,
            error=err_label,
        )

    # 4. Embed chunks in batches (async I/O -- no DB session held open)
    progress("Indexing document", completed_chunks=0, total_chunks=len(partitioned.chunks))
    batch_size = settings.embedding_batch_size
    all_embeddings: list[list[float]] = []
    for i in range(0, len(partitioned.chunks), batch_size):
        progress("Indexing document", completed_chunks=i, total_chunks=len(partitioned.chunks))
        batch_texts = [c.text for c in partitioned.chunks[i : i + batch_size]]
        batch_embeddings = await embedder.embed_texts(batch_texts)
        all_embeddings.extend(batch_embeddings)

    chunk_ids = [uuid.uuid4() for _ in partitioned.chunks]

    # 5. Atomic DB transaction: delete old chunks, insert new ones, update doc
    progress(
        "Saving searchable document",
        completed_chunks=len(partitioned.chunks),
        total_chunks=len(partitioned.chunks),
    )
    with session_factory() as session:
        project_tenant_id = get_project_tenant_id(session, project_id)
        existing_doc = find_existing(session, filename, project_id)
        if existing_doc is not None:
            old_chunks = session.exec(
                select(DocumentChunk).where(DocumentChunk.document_id == existing_doc.id)
            ).all()
            if old_chunks:
                old_ids = [str(c.id) for c in old_chunks]
                await vectors.delete(old_ids)
                logger.info("Deleted %d old chunks for %s", len(old_ids), filename)

        doc = record_processed(
            session,
            source_path=filename,
            title=display_title,
            mime_type=mime_type,
            project_id=project_id,
            content_hash=content_hash,
            chunk_count=len(partitioned.chunks),
            processing_status="complete",
            connector_config_id=connector_config_id,
            extra_metadata=document_metadata(
                existing=existing_doc.extra_metadata if existing_doc else None,
                partitioned=partitioned,
                source_metadata=extra_metadata,
            ),
            snapshot_on_complete=False,
        )
        doc_id = doc.id
        replace_document_structure(
            session=session,
            document=doc,
            chunks=partitioned.chunks,
            elements=partitioned.elements,
            chunk_ids=chunk_ids,
        )

        snapshot_document_best_effort(session=session, document_id=doc_id)
        session.commit()

    # Upsert vectors after DB commit succeeds
    vector_metadata_base: dict = {
        "filename": filename,
        "project_id": str(project_id),
        "document_id": str(doc_id),
    }
    if project_tenant_id is not None:
        vector_metadata_base["tenant_id"] = str(project_tenant_id)
    vector_records = [
        VectorRecord(
            id=str(chunk_ids[i]),
            embedding=all_embeddings[i],
            metadata={
                **vector_metadata_base,
                "chunk_index": partitioned.chunks[i].index,
                **partitioned.chunks[i].metadata_json,
            },
            content=partitioned.chunks[i].text,
        )
        for i in range(len(partitioned.chunks))
    ]
    await vectors.upsert(vector_records)

    logger.info(
        "Processed %s: %d chunks embedded and stored",
        filename,
        len(partitioned.chunks),
    )
    return ProcessResult(
        filename=filename,
        status="processed",
        document_id=doc_id,
        chunk_count=len(partitioned.chunks),
    )
