"""Upsert phase for batch document ingestion."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from typing import Any

from sqlmodel import select

from backend.core.ingestion.document_persistence import (
    document_metadata,
    mark_staged_document_failed,
    replace_document_structure,
    snapshot_document_best_effort,
)
from backend.core.ingestion.results import ProcessResult, SyncResult
from backend.core.ingestion.tracker import find_existing, record_processed
from backend.core.vectors.base import VectorRecord
from backend.models.documents.documents import DocumentChunk

logger = logging.getLogger(__name__)


async def upsert_batch_results(
    *,
    result: SyncResult,
    file_metadata: dict[str, dict],
    embeddings_map: dict[str, list[float]],
    project_id: uuid.UUID,
    project_tenant_id: uuid.UUID | None,
    vectors,
    session_factory,
    ops,
    on_progress: Callable[[str, int, int], None] | None,
) -> None:
    for file_idx, (filename, meta) in enumerate(file_metadata.items()):
        try:
            await _upsert_one_file(
                filename=filename,
                meta=meta,
                embeddings_map=embeddings_map,
                project_id=project_id,
                project_tenant_id=project_tenant_id,
                vectors=vectors,
                session_factory=session_factory,
                result=result,
                ops=ops,
            )
            if on_progress:
                on_progress("upsert", file_idx + 1, len(file_metadata))
        except Exception as exc:
            logger.exception("Failed to store %s after batch embedding", filename)
            with session_factory() as session:
                mark_staged_document_failed(
                    session=session,
                    document_id=meta.get("document_id"),
                    processing_error="upsert_failed",
                )
                session.commit()
            result.failed += 1
            result.results.append(
                ProcessResult(
                    filename=filename,
                    status="failed",
                    document_id=meta.get("document_id"),
                    error="upsert_failed",
                )
            )
            if ops is not None:
                ops.log_decision(
                    filename,
                    "failed",
                    details={"reason": "upsert_failed"},
                    reasoning=f"Upsert failed: {str(exc)[:200]}",
                )
                ops.log_error(filename, f"upsert_failed: {str(exc)[:500]}")
                ops.update_progress(
                    processed=result.processed,
                    skipped=result.skipped,
                    failed=result.failed,
                )


async def _upsert_one_file(
    *,
    filename: str,
    meta: dict[str, Any],
    embeddings_map: dict[str, list[float]],
    project_id: uuid.UUID,
    project_tenant_id: uuid.UUID | None,
    vectors,
    session_factory,
    result: SyncResult,
    ops,
) -> None:
    chunk_ids = meta["chunk_ids"]
    chunks = meta["chunks"]
    elements = meta["elements"]
    partitioned = meta["partitioned"]
    content_hash = meta["content_hash"]
    mime_type = meta["mime_type"]
    vector_metadata_base: dict = {"filename": filename, "project_id": str(project_id)}
    if project_tenant_id is not None:
        vector_metadata_base["tenant_id"] = str(project_tenant_id)
    file_vectors = []
    for index, chunk in enumerate(chunks):
        chunk_id = str(chunk_ids[index])
        embedding = embeddings_map.get(chunk_id)
        if embedding is None:
            logger.warning("Missing embedding for chunk %s of %s", chunk_id, filename)
            continue
        file_vectors.append(
            VectorRecord(
                id=chunk_id,
                embedding=embedding,
                metadata={
                    **vector_metadata_base,
                    "chunk_index": chunk.index,
                    **chunk.metadata_json,
                },
                content=chunk.text,
            )
        )

    with session_factory() as session:
        existing_doc = find_existing(session, filename, project_id)
        if existing_doc is not None:
            old_chunks = session.exec(
                select(DocumentChunk).where(DocumentChunk.document_id == existing_doc.id)
            ).all()
            if old_chunks:
                await vectors.delete([str(chunk.id) for chunk in old_chunks])

        doc = record_processed(
            session,
            source_path=filename,
            title=filename,
            mime_type=mime_type,
            project_id=project_id,
            content_hash=content_hash,
            chunk_count=len(chunks),
            processing_status="complete",
            extra_metadata=document_metadata(
                existing=existing_doc.extra_metadata if existing_doc else None,
                partitioned=partitioned,
            ),
            snapshot_on_complete=False,
            tenant_id=project_tenant_id,
        )
        doc_id = doc.id
        replace_document_structure(
            session=session,
            document=doc,
            chunks=chunks,
            elements=elements,
            chunk_ids=chunk_ids,
        )
        snapshot_document_best_effort(session=session, document_id=doc_id)
        session.commit()

    for vector in file_vectors:
        vector.metadata["document_id"] = str(doc_id)
    await vectors.upsert(file_vectors)
    result.processed += 1
    result.results.append(
        ProcessResult(
            filename=filename,
            status="processed",
            document_id=doc_id,
            chunk_count=len(file_vectors),
        )
    )

    if ops is not None:
        ops.log_decision(
            filename,
            "processed",
            details={"chunk_count": len(file_vectors), "document_id": str(doc_id)},
            reasoning="Batch embedding succeeded",
        )
        ops.update_progress(
            processed=result.processed,
            skipped=result.skipped,
            failed=result.failed,
        )


__all__ = ["upsert_batch_results"]
