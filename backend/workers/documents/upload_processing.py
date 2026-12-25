"""Upload worker runners for document and DataTable ingestion."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from backend.core.jobs.failure_codes import ERROR_CODE_KEY, failure_code
from backend.models.connectors.ingestion_jobs import IngestionJob

logger = logging.getLogger(__name__)


def run_document_upload(
    job_id: str,
    staging_key: str,
    filename: str,
    mime_type: str,
    *,
    refresh_settings: Callable[[], None],
    get_session: Callable[[], Any],
    load_staging: Callable[[str], bytes],
    update_job: Callable[..., None],
    get_pipeline: Callable[[], Any],
    get_loop: Callable[[], Any],
    announce_documents_ingested: Callable[..., None],
) -> None:
    """Process a single staged document upload."""

    jid = uuid.UUID(job_id)
    refresh_settings()

    try:
        with get_session() as session:
            job = session.get(IngestionJob, jid)
            if job is None:
                logger.error("Job %s not found, skipping", jid)
                return
            project_id = job.project_id
            started_by = job.started_by

        data = load_staging(staging_key)

        update_job(jid, status="running", started_at=datetime.now(timezone.utc), total_files=1)

        pipeline = get_pipeline()
        loop = get_loop()
        result = loop.run_until_complete(
            pipeline.process_file(
                filename=filename,
                data=data,
                mime_type=mime_type,
                project_id=project_id,
            )
        )

        update_job(
            jid,
            status="complete" if result.status != "failed" else "failed",
            completed_at=datetime.now(timezone.utc),
            processed_files=1 if result.status == "processed" else 0,
            skipped_files=1 if result.status == "skipped" else 0,
            failed_files=1 if result.status == "failed" else 0,
            error_message=result.error,
            result_details={
                "asset_kind": result.asset_kind,
                "document_id": str(result.document_id) if result.document_id else None,
                "file_id": str(result.file_id) if result.file_id else None,
                "chunk_count": result.chunk_count,
            },
        )
        logger.info("Job %s complete: %s (%s)", jid, filename, result.status)

        if result.status == "processed" and result.document_id is not None:
            announce_documents_ingested(
                project_id,
                started_by=started_by,
                document_ids=[result.document_id],
            )

    except Exception as exc:
        logger.exception("Job %s failed: %s", jid, filename)
        update_job(
            jid,
            status="failed",
            completed_at=datetime.now(timezone.utc),
            failed_files=1,
            error_message=f"Upload failed: {type(exc).__name__}",
            failure=exc,
        )


def run_datatable_upload(
    job_id: str,
    staging_key: str,
    display_name: str,
    filename: str,
    content_hash: str,
    append_to_table_id: str | None = None,
    replace_table_id: str | None = None,
    *,
    refresh_settings: Callable[[], None],
    get_session: Callable[[], Any],
    load_staging: Callable[[str], bytes],
    update_job: Callable[..., None],
) -> None:
    """Parse a staged CSV/Excel blob and materialize it as a DataTable.

    ``append_to_table_id``: when set, the parsed rows are appended to
    that existing DataTable (chunked-upload path for extracts larger
    than the per-file bound) instead of creating a new table.
    ``replace_table_id``: when set, the parsed rows replace every row of
    that existing uploaded DataTable as a new transaction. Both enforce
    the table's column set; a mismatch or an ineligible target fails the
    job with the detail rather than corrupting the table.
    """

    from backend.core.tables.ingestion.core import (
        append_table_from_dataframe,
        compute_content_hash,
        create_table_from_dataframe,
        parse_file,
    )
    from backend.core.tables.ingestion.replace import replace_table_from_dataframe
    from backend.core.tables.producers import UPLOAD_PRODUCER_KIND

    jid = uuid.UUID(job_id)
    refresh_settings()

    try:
        with get_session() as session:
            job = session.get(IngestionJob, jid)
            if job is None:
                logger.error("Job %s not found, skipping", jid)
                return
            project_id = job.project_id
            started_by = job.started_by

        data = load_staging(staging_key)

        actual_hash = compute_content_hash(data)
        if actual_hash != content_hash:
            logger.error(
                "Staged bytes hash mismatch for job %s (expected=%s actual=%s)",
                jid,
                content_hash,
                actual_hash,
            )
            update_job(
                jid,
                status="failed",
                completed_at=datetime.now(timezone.utc),
                failed_files=1,
                error_message="Staging integrity check failed",
            )
            return

        update_job(
            jid,
            status="running",
            started_at=datetime.now(timezone.utc),
            total_files=1,
        )

        try:
            df = parse_file(data, filename)
        except Exception as exc:
            logger.warning("Datatable upload parse error for %s: %s", filename, exc)
            update_job(
                jid,
                status="failed",
                completed_at=datetime.now(timezone.utc),
                failed_files=1,
                error_message=f"Parse error: {type(exc).__name__}",
            )
            return

        with get_session() as session:
            target_id = append_to_table_id or replace_table_id
            if target_id is not None:
                write_existing = (
                    append_table_from_dataframe
                    if append_to_table_id is not None
                    else replace_table_from_dataframe
                )
                verb = "Append" if append_to_table_id is not None else "Replace"
                try:
                    write_options = {"schema_actor_id": started_by} if append_to_table_id else {}
                    dt = write_existing(
                        session=session,
                        datatable_id=uuid.UUID(target_id),
                        project_id=project_id,
                        df=df,
                        source_filename=filename,
                        content_hash=actual_hash,
                        **write_options,
                    )
                except ValueError as exc:
                    logger.warning("Datatable %s rejected for job %s: %s", verb.lower(), jid, exc)
                    update_job(
                        jid,
                        status="failed",
                        completed_at=datetime.now(timezone.utc),
                        failed_files=1,
                        error_message=f"{verb} rejected: {exc}",
                    )
                    return
            else:
                dt = create_table_from_dataframe(
                    session=session,
                    project_id=project_id,
                    display_name=display_name,
                    df=df,
                    source_filename=filename,
                    content_hash=actual_hash,
                    producer_kind=UPLOAD_PRODUCER_KIND,
                )
            datatable_id = dt.id
            row_count = dt.row_count
            column_count = len(dt.columns)

        update_job(
            jid,
            status="complete",
            completed_at=datetime.now(timezone.utc),
            processed_files=1,
            result_details={
                "datatable_id": str(datatable_id),
                "row_count": row_count,
                "column_count": column_count,
                "content_hash": actual_hash,
            },
        )
        logger.info(
            "Datatable upload job %s complete: %s -> %s (%d rows)",
            jid,
            filename,
            datatable_id,
            row_count,
        )

    except Exception as exc:
        logger.exception("Datatable upload job %s failed", jid)
        update_job(
            jid,
            status="failed",
            completed_at=datetime.now(timezone.utc),
            failed_files=1,
            error_message=f"Datatable upload failed: {type(exc).__name__}",
            failure=exc,
        )


def run_bulk_upload(
    job_id: str,
    file_keys: list[dict],
    use_batch: bool = False,
    *,
    refresh_settings: Callable[[], None],
    get_session: Callable[[], Any],
    load_staging: Callable[[str], bytes],
    update_job: Callable[..., None],
    get_pipeline: Callable[[], Any],
    get_loop: Callable[[], Any],
    announce_documents_ingested: Callable[..., None],
) -> None:
    """Process multiple staged document uploads."""

    from backend.core.ops.runner import PipelineOps

    jid = uuid.UUID(job_id)
    refresh_settings()

    with get_session() as session:
        job = session.get(IngestionJob, jid)
        if job is None:
            logger.error("Job %s not found", jid)
            return
        project_id = job.project_id
        started_by = job.started_by

    update_job(
        jid,
        status="running",
        started_at=datetime.now(timezone.utc),
        total_files=len(file_keys),
    )

    pipeline = get_pipeline()
    loop = get_loop()

    try:
        files_data = []
        for fk in file_keys:
            data = load_staging(fk["staging_key"])
            files_data.append(
                {
                    "filename": fk["filename"],
                    "data": data,
                    "mime_type": fk["mime_type"],
                }
            )

        with PipelineOps(
            get_session,
            project_id,
            "document_ingestion",
            total_items=len(files_data),
            job_id=jid,
        ) as ops:
            if use_batch:

                def _on_progress(phase: str, current: int, total: int) -> None:
                    details = {"phase": phase, "current": current, "total": total}
                    update_job(jid, result_details=details)

                sync_result = loop.run_until_complete(
                    pipeline.process_files_batch(
                        files=files_data,
                        project_id=project_id,
                        on_progress=_on_progress,
                        ops=ops,
                    )
                )
            else:
                from backend.core.ingestion.pipeline import SyncResult

                sync_result = SyncResult(files_found=len(files_data))
                for idx, f in enumerate(files_data):
                    if idx < ops.start_index:
                        continue
                    filename = f["filename"]
                    try:
                        pr = loop.run_until_complete(
                            pipeline.process_file(
                                filename=filename,
                                data=f["data"],
                                mime_type=f["mime_type"],
                                project_id=project_id,
                            )
                        )
                        sync_result.results.append(pr)
                        if pr.status == "processed":
                            sync_result.processed += 1
                        elif pr.status == "skipped":
                            sync_result.skipped += 1
                        else:
                            sync_result.failed += 1

                        ops.log_decision(
                            filename,
                            pr.status,
                            details={
                                "chunk_count": pr.chunk_count,
                                "asset_kind": pr.asset_kind,
                                "document_id": str(pr.document_id) if pr.document_id else None,
                                "file_id": str(pr.file_id) if pr.file_id else None,
                            },
                            reasoning=pr.error or "",
                        )
                        if pr.status == "failed" and pr.error:
                            ops.log_error(filename, pr.error)
                    except Exception as exc:
                        logger.exception("Failed to process %s", filename)
                        sync_result.failed += 1
                        sync_result.failure_code = sync_result.failure_code or failure_code(exc)
                        ops.log_error(filename, str(exc)[:500])

                    ops.checkpoint(idx + 1)
                    ops.update_progress(
                        processed=sync_result.processed,
                        skipped=sync_result.skipped,
                        failed=sync_result.failed,
                    )
                    update_job(
                        jid,
                        processed_files=sync_result.processed,
                        skipped_files=sync_result.skipped,
                        failed_files=sync_result.failed,
                    )

                total_chunks = sum(r.chunk_count for r in sync_result.results)
                ops.update_metrics(
                    {
                        "files_found": sync_result.files_found,
                        "files_processed": sync_result.processed,
                        "files_skipped": sync_result.skipped,
                        "files_failed": sync_result.failed,
                        "total_chunks": total_chunks,
                    }
                )

        errors = [r.error for r in sync_result.results if r.error]
        update_job(
            jid,
            status=(
                "complete"
                if sync_result.failed == 0
                else "failed"
                if sync_result.processed == 0
                else "complete"
            ),
            completed_at=datetime.now(timezone.utc),
            processed_files=sync_result.processed,
            skipped_files=sync_result.skipped,
            failed_files=sync_result.failed,
            error_message="\n".join(errors) if errors else None,
            result_details={ERROR_CODE_KEY: sync_result.failure_code},
        )
        logger.info(
            "Bulk job %s complete: %d processed, %d skipped, %d failed (batch=%s)",
            jid,
            sync_result.processed,
            sync_result.skipped,
            sync_result.failed,
            use_batch,
        )

        if sync_result.processed > 0:
            processed_doc_ids = [
                r.document_id
                for r in sync_result.results
                if r.status == "processed" and r.document_id is not None
            ]
            announce_documents_ingested(
                project_id,
                started_by=started_by,
                document_ids=processed_doc_ids,
            )

    except Exception as exc:
        logger.exception("Bulk job %s failed", jid)
        update_job(
            jid,
            status="failed",
            completed_at=datetime.now(timezone.utc),
            error_message=f"Bulk upload failed: {type(exc).__name__}",
            failure=exc,
        )
