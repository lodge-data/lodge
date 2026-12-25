"""Inline fallback for embedders that do not support batch ingestion."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Awaitable, Callable
from typing import Any

from backend.core.ingestion.results import ProcessResult, SyncResult
from backend.core.jobs.failure_codes import failure_code

logger = logging.getLogger(__name__)


async def process_files_inline_fallback(
    *,
    files: list[dict],
    project_id: uuid.UUID,
    process_file: Callable[..., Awaitable[ProcessResult]],
    ops: Any | None,
) -> SyncResult:
    result = SyncResult(files_found=len(files))
    start_idx = ops.start_index if ops else 0
    for idx, file_info in enumerate(files):
        if idx < start_idx:
            continue
        filename = file_info["filename"]
        try:
            pr = await process_file(
                filename=filename,
                data=file_info["data"],
                mime_type=file_info["mime_type"],
                project_id=project_id,
            )
            result.results.append(pr)
            if pr.status == "processed":
                result.processed += 1
            elif pr.status == "skipped":
                result.skipped += 1
            else:
                result.failed += 1

            if ops is not None:
                ops.log_decision(
                    filename,
                    pr.status,
                    details={
                        "chunk_count": pr.chunk_count,
                        "document_id": str(pr.document_id) if pr.document_id else None,
                    },
                    reasoning=pr.error or "",
                )
                if pr.status == "failed" and pr.error:
                    ops.log_error(filename, pr.error)
        except Exception as exc:
            logger.exception("Failed to process %s", filename)
            result.failed += 1
            result.failure_code = result.failure_code or failure_code(exc)
            if ops is not None:
                ops.log_error(filename, str(exc)[:500])

        if ops is not None:
            ops.checkpoint(idx + 1)
            ops.update_progress(
                processed=result.processed,
                skipped=result.skipped,
                failed=result.failed,
            )

    if ops is not None:
        total_chunks = sum(row.chunk_count for row in result.results)
        ops.update_metrics(
            {
                "files_found": result.files_found,
                "files_processed": result.processed,
                "files_skipped": result.skipped,
                "files_failed": result.failed,
                "total_chunks": total_chunks,
            }
        )
    return result


__all__ = ["process_files_inline_fallback"]
