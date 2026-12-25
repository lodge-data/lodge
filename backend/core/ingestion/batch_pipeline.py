"""Batch embedding ingestion path."""

from __future__ import annotations

import asyncio
import logging
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from backend.core.ingestion.batch_fallback import process_files_inline_fallback
from backend.core.ingestion.batch_upsert import upsert_batch_results
from backend.core.ingestion.document_persistence import (
    mark_staged_document_failed,
    stage_source_document_with_blob,
)
from backend.core.ingestion.results import ProcessResult, SyncResult
from backend.core.ingestion.tracker import (
    compute_hash,
    needs_processing,
    record_processed,
)
from backend.models.projects.projects import get_project_tenant_id

logger = logging.getLogger(__name__)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def process_files_batch_impl(
    *,
    files: list[dict],
    project_id: uuid.UUID,
    poll_interval: int,
    on_progress: Callable[[str, int, int], None] | None,
    ops: Any | None,
    ensure_collection: Callable[[], Any],
    embedder,
    vectors,
    session_factory,
    object_storage,
    partition_document_func,
    process_file,
) -> SyncResult:
    await ensure_collection()

    if not embedder.supports_batch():
        logger.info("Embedder does not support batch mode, falling back to inline")
        return await process_files_inline_fallback(
            files=files,
            project_id=project_id,
            process_file=process_file,
            ops=ops,
        )

    result = SyncResult(files_found=len(files))

    with session_factory() as session:
        project_tenant_id = get_project_tenant_id(session, project_id)

    if ops is not None:
        ops.update_metrics({"current_phase": "extract", "total_files": len(files)})

    all_chunks: list[dict] = []
    file_metadata: dict[str, dict] = {}

    for i, file_info in enumerate(files):
        filename = file_info["filename"]
        data = file_info["data"]
        mime_type = file_info["mime_type"]

        if on_progress:
            on_progress("extract", i + 1, len(files))

        content_hash = compute_hash(data)

        with session_factory() as session:
            should_process, existing = needs_processing(session, filename, project_id, content_hash)
            if not should_process:
                result.skipped += 1
                result.results.append(
                    ProcessResult(
                        filename=filename,
                        status="skipped",
                        document_id=existing.id if existing else None,
                    )
                )
                if ops is not None:
                    ops.log_decision(
                        filename,
                        "skipped",
                        details={"reason": "content unchanged (hash match)"},
                        reasoning="Content hash matches existing document",
                    )
                continue

        staged_doc_id, blob_error = stage_source_document_with_blob(
            session_factory=session_factory,
            object_storage=object_storage,
            filename=filename,
            title=filename,
            mime_type=mime_type,
            project_id=project_id,
            content_hash=content_hash,
            data=data,
        )
        if blob_error:
            result.failed += 1
            result.results.append(
                ProcessResult(
                    filename=filename,
                    status="failed",
                    document_id=staged_doc_id,
                    error=blob_error,
                )
            )
            if ops is not None:
                ops.log_decision(
                    filename,
                    "failed",
                    details={"reason": blob_error},
                    reasoning="Source blob persistence failed",
                )
                ops.log_error(filename, blob_error)
            continue

        partitioned = partition_document_func(data, mime_type, filename)
        if partitioned is None or not partitioned.chunks:
            err_label = "no_chunks" if partitioned is not None else "extraction_failed"
            with session_factory() as session:
                doc = record_processed(
                    session,
                    source_path=filename,
                    title=filename,
                    mime_type=mime_type,
                    project_id=project_id,
                    content_hash=content_hash,
                    chunk_count=0,
                    processing_status="failed",
                    processing_error=err_label,
                    tenant_id=project_tenant_id,
                )
                session.commit()
            result.failed += 1
            result.results.append(
                ProcessResult(
                    filename=filename,
                    status="failed",
                    document_id=doc.id,
                    error=err_label,
                )
            )
            if ops is not None:
                ops.log_decision(
                    filename,
                    "failed",
                    details={"reason": err_label},
                    reasoning=(
                        "Unstructured partition produced zero chunks"
                        if err_label == "no_chunks"
                        else "Unstructured partition raised / rejected"
                    ),
                )
                ops.log_error(filename, err_label)
            continue

        chunk_ids = [uuid.uuid4() for _ in partitioned.chunks]
        file_metadata[filename] = {
            "document_id": staged_doc_id,
            "content_hash": content_hash,
            "mime_type": mime_type,
            "chunk_ids": chunk_ids,
            "chunks": partitioned.chunks,
            "elements": partitioned.elements,
            "partitioned": partitioned,
        }
        for j, chunk in enumerate(partitioned.chunks):
            all_chunks.append(
                {
                    "chunk_id": str(chunk_ids[j]),
                    "text": chunk.text,
                    "filename": filename,
                    "chunk_index": chunk.index,
                    "token_count": chunk.token_count,
                }
            )

    if not all_chunks:
        logger.info("No chunks to embed after extraction phase")
        if ops is not None:
            ops.update_progress(
                processed=result.processed,
                skipped=result.skipped,
                failed=result.failed,
            )
        return result

    logger.info(
        "Phase 1 complete: %d files -> %d chunks to embed",
        len(file_metadata),
        len(all_chunks),
    )

    if ops is not None:
        ops.checkpoint(
            next_index=1,
            extra={"phase": "submit_batch", "total_chunks": len(all_chunks)},
        )
        ops.update_metrics(
            {
                "current_phase": "submit_batch",
                "extract_completed_at": _now_iso(),
                "total_chunks": len(all_chunks),
                "files_to_embed": len(file_metadata),
            }
        )

    embeddings_map = await _embed_batches(
        embedder=embedder,
        all_chunks=all_chunks,
        poll_interval=poll_interval,
        on_progress=on_progress,
    )
    if isinstance(embeddings_map, str):
        return _mark_batch_failed(
            result=result,
            session_factory=session_factory,
            file_metadata=file_metadata,
            ops=ops,
            error=embeddings_map,
        )

    if ops is not None:
        ops.checkpoint(
            next_index=2,
            extra={"phase": "upsert", "total_embeddings": len(embeddings_map)},
        )
        ops.update_metrics(
            {
                "current_phase": "upsert",
                "submit_batch_completed_at": _now_iso(),
                "total_embeddings": len(embeddings_map),
            }
        )

    if on_progress:
        on_progress("upsert", 0, len(file_metadata))

    await upsert_batch_results(
        result=result,
        file_metadata=file_metadata,
        embeddings_map=embeddings_map,
        project_id=project_id,
        project_tenant_id=project_tenant_id,
        vectors=vectors,
        session_factory=session_factory,
        ops=ops,
        on_progress=on_progress,
    )

    if ops is not None:
        total_chunks = sum(row.chunk_count for row in result.results)
        ops.update_metrics(
            {
                "current_phase": "complete",
                "upsert_completed_at": _now_iso(),
                "files_found": result.files_found,
                "files_processed": result.processed,
                "files_skipped": result.skipped,
                "files_failed": result.failed,
                "total_chunks": total_chunks,
            }
        )
        ops.update_progress(
            processed=result.processed,
            skipped=result.skipped,
            failed=result.failed,
        )

    logger.info(
        "Batch complete: %d processed, %d skipped, %d failed",
        result.processed,
        result.skipped,
        result.failed,
    )
    return result


async def _embed_batches(
    *,
    embedder,
    all_chunks: list[dict],
    poll_interval: int,
    on_progress: Callable[[str, int, int], None] | None,
) -> dict[str, list[float]] | str:
    max_batch_size = 50_000
    texts = [chunk["text"] for chunk in all_chunks]
    custom_ids = [chunk["chunk_id"] for chunk in all_chunks]
    embeddings_map: dict[str, list[float]] = {}
    num_batches = (len(texts) + max_batch_size - 1) // max_batch_size
    logger.info("Submitting %d chunks in %d batch(es)", len(texts), num_batches)

    for batch_idx in range(num_batches):
        start = batch_idx * max_batch_size
        end = min(start + max_batch_size, len(texts))
        batch_texts = texts[start:end]
        batch_ids = custom_ids[start:end]

        if on_progress:
            on_progress("submit_batch", batch_idx + 1, num_batches)

        batch_job = await embedder.submit_batch(batch_texts, batch_ids)
        logger.info(
            "Batch %d/%d submitted: %s (%d chunks)",
            batch_idx + 1,
            num_batches,
            batch_job.job_id,
            len(batch_texts),
        )

        while batch_job.status not in ("complete", "failed"):
            await asyncio.sleep(poll_interval)
            batch_job = await embedder.poll_batch(batch_job)
            if on_progress:
                on_progress("polling", batch_idx + 1, num_batches)

        if batch_job.status == "failed":
            logger.error("Batch %d failed: %s", batch_idx + 1, batch_job.error)
            return f"batch_embedding_failed: {batch_job.error}"

        batch_results = await embedder.retrieve_batch_results(batch_job)
        embeddings_map.update(batch_results)
        logger.info(
            "Batch %d/%d complete: %d embeddings retrieved",
            batch_idx + 1,
            num_batches,
            len(batch_results),
        )

    logger.info("All batches complete: %d total embeddings", len(embeddings_map))
    return embeddings_map


def _mark_batch_failed(
    *,
    result: SyncResult,
    session_factory,
    file_metadata: dict[str, dict],
    ops,
    error: str,
) -> SyncResult:
    with session_factory() as session:
        for meta in file_metadata.values():
            mark_staged_document_failed(
                session=session,
                document_id=meta.get("document_id"),
                processing_error="batch_embedding_failed",
            )
        session.commit()
    for filename, meta in file_metadata.items():
        result.failed += 1
        result.results.append(
            ProcessResult(
                filename=filename,
                status="failed",
                document_id=meta.get("document_id"),
                error=error,
            )
        )
        if ops is not None:
            ops.log_decision(
                filename,
                "failed",
                details={"reason": "batch_embedding_failed"},
                reasoning=f"Batch job failed: {error.removeprefix('batch_embedding_failed: ')}",
            )
            ops.log_error(filename, error)
    if ops is not None:
        ops.update_progress(
            processed=result.processed,
            skipped=result.skipped,
            failed=result.failed,
        )
    return result
__all__ = ["process_files_batch_impl"]
