"""Connector sync stream runner for the ingestion worker."""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from backend.core.connectors.sources.skipped_items import record_skipped_items


@dataclass(frozen=True)
class ConnectorSyncRunResult:
    sync_result: Any
    result_details: dict
    cumulative_processed_document_ids: set[uuid.UUID]
    prior_document_count: int


def record_progress_update_due(
    *,
    done: int,
    expected_total: int | None,
    last_done: int,
    now: float,
    last_updated_at: float,
    min_seconds: float,
) -> bool:
    """Bound persisted progress writes while a stream is still discovering rows.

    The ``done == expected_total`` arm exists so a finite listing always
    persists its final row. Streaming sources report no expected total, so the
    running total tracks ``done`` row by row and a total-based arm would force
    a persisted update (three database round-trips) for every row; for those
    sources only the time bound applies, and the completion path persists the
    final counts.
    """

    if done == 1:
        return True
    if expected_total is not None and done == expected_total:
        return True
    return done != last_done and now - last_updated_at >= min_seconds


def processed_file_count(
    *,
    prior_processed_files: int,
    prior_document_count: int,
    attempt_processed: int,
    attempt_document_ids: int,
    document_ids: set[uuid.UUID],
) -> int:
    """Files processed so far across every attempt of one sync job.

    A resumed attempt may process a document again, so documents count once
    each by id. Every other processed file (a table, an image, a video) counts
    by number, carried over from earlier attempts and added from this one.
    """
    earlier_other_files = max(prior_processed_files - prior_document_count, 0)
    attempt_other_files = max(attempt_processed - attempt_document_ids, 0)
    return earlier_other_files + attempt_other_files + len(document_ids)


def run_connector_sync_streams(
    *,
    source: Any,
    connector_snapshot: Any,
    streams: list[Any],
    pipeline: Any,
    loop: Any,
    session_factory: Callable[[], Any],
    project_id: uuid.UUID,
    job_id: uuid.UUID,
    connector_id: uuid.UUID,
    started_by: uuid.UUID | None,
    dispatch_context: dict | None,
    cumulative_processed_document_ids: set[uuid.UUID],
    prior_processed_files: int,
    prior_skipped_files: int,
    prior_failed_files: int,
    prior_total_files: int,
    should_cancel: Callable[[], bool],
    update_job: Callable[..., None],
    update_pipeline_connector_progress: Callable[..., None],
    announce_documents_ingested: Callable[..., None],
    listing_progress_update_every_files: int,
    listing_progress_update_min_seconds: float,
    pipeline_node_progress_update_min_seconds: float,
    reprocess: bool = False,
) -> ConnectorSyncRunResult:
    """Read all connector streams while emitting job and pipeline progress."""

    from backend.core.connectors.runtime import (
        StreamReader,
        SyncCancelledError,
        SyncResult,
    )
    from backend.core.ops.runner import PipelineOps

    announced_document_ids: set[uuid.UUID] = set(cumulative_processed_document_ids)
    prior_document_count = len(cumulative_processed_document_ids)
    expected_total = getattr(source, "expected_total_files", lambda: None)()

    def _announce_new_documents(document_ids: list[uuid.UUID]) -> None:
        fresh = [doc_id for doc_id in document_ids if doc_id not in announced_document_ids]
        if not fresh:
            return
        announce_documents_ingested(
            project_id,
            started_by=started_by,
            document_ids=fresh,
            ingestion_job_id=job_id,
            connector_id=connector_id,
        )
        announced_document_ids.update(fresh)

    on_last_stream = False
    running_aggregate = SyncResult()
    last_listing_count = 0
    last_listing_update_at = 0.0
    last_pipeline_progress_at = 0.0
    last_pipeline_progress_done = -1
    last_extraction_progress_at = 0.0
    active_extractions: dict[str, dict[str, Any]] = {}

    def _file_counts(stream_result: SyncResult) -> tuple[int, int, int, int]:
        cumulative_processed_document_ids.update(stream_result.processed_document_ids)
        processed = processed_file_count(
            prior_processed_files=prior_processed_files,
            prior_document_count=prior_document_count,
            attempt_processed=running_aggregate.processed + stream_result.processed,
            attempt_document_ids=len(running_aggregate.processed_document_ids)
            + len(stream_result.processed_document_ids),
            document_ids=cumulative_processed_document_ids,
        )
        skipped = prior_skipped_files + running_aggregate.skipped + stream_result.skipped
        failed = prior_failed_files + running_aggregate.failed + stream_result.failed
        total = (
            expected_total
            if expected_total is not None
            else max(
                prior_total_files,
                prior_total_files + running_aggregate.files_found + stream_result.files_found,
            )
        )
        return processed, skipped, failed, total

    def _total_known(stream_result: SyncResult) -> bool:
        """Whether the visible total is final rather than the count found so far."""
        return expected_total is not None or (stream_result.listing_complete and on_last_stream)

    def _progress_message(verb: str, done: int, total: int, known: bool) -> str:
        if known:
            return f"{verb} {done} of {total} item(s)"
        return f"{verb} {done} item(s) so far"

    def _on_listing_progress(stream_result: SyncResult) -> None:
        nonlocal last_listing_count, last_listing_update_at
        files_seen = running_aggregate.files_found + stream_result.files_found
        now = time.monotonic()
        should_emit = (
            files_seen == 1
            or files_seen - last_listing_count >= listing_progress_update_every_files
            or now - last_listing_update_at >= listing_progress_update_min_seconds
        )
        if not should_emit:
            return
        last_listing_count = files_seen
        last_listing_update_at = now
        visible_total = expected_total if expected_total is not None else files_seen
        total_known = _total_known(stream_result)
        update_job(
            job_id,
            total_files=visible_total,
            result_details={
                "phase": "listing_source_files",
                "phase_label": "Listing source files",
                "status_message": None,
                "current": files_seen,
                "total_known": total_known,
            },
        )
        update_pipeline_connector_progress(
            job_id=job_id,
            dispatch_context=dispatch_context,
            counts={
                "total_files": visible_total,
                "processed_files": running_aggregate.processed,
                "skipped_files": running_aggregate.skipped,
                "failed_files": running_aggregate.failed,
                "current": files_seen,
                "total_known": total_known,
                "status_message": None,
            },
            phase="listing_source_files",
            phase_label="Listing source files",
            message=_progress_message("Found", files_seen, visible_total, total_known),
        )

    def _on_file_progress(stream_result: SyncResult) -> None:
        nonlocal last_pipeline_progress_at, last_pipeline_progress_done
        processed_files, skipped_files, failed_files, total_files = _file_counts(stream_result)
        done_files = processed_files + skipped_files + failed_files
        progress_now = time.monotonic()
        should_emit_progress = record_progress_update_due(
            done=done_files,
            expected_total=expected_total,
            last_done=last_pipeline_progress_done,
            now=progress_now,
            last_updated_at=last_pipeline_progress_at,
            min_seconds=pipeline_node_progress_update_min_seconds,
        )
        if should_emit_progress:
            last_pipeline_progress_at = progress_now
            last_pipeline_progress_done = done_files
            total_known = _total_known(stream_result)
            update_job(
                job_id,
                processed_files=processed_files,
                skipped_files=skipped_files,
                failed_files=failed_files,
                total_files=total_files,
                result_details={
                    "phase": "processing_source_files",
                    "phase_label": "Processing source files",
                    "status_message": None,
                    "current": done_files,
                    "total": total_files,
                    "total_known": total_known,
                    "active_extractions": list(active_extractions.values()),
                    "processed_document_ids": [
                        str(document_id)
                        for document_id in sorted(cumulative_processed_document_ids)
                    ],
                },
            )
            update_pipeline_connector_progress(
                job_id=job_id,
                dispatch_context=dispatch_context,
                counts={
                    "total_files": total_files,
                    "processed_files": processed_files,
                    "skipped_files": skipped_files,
                    "failed_files": failed_files,
                    "current": done_files,
                    "total": total_files,
                    "total_known": total_known,
                    "status_message": None,
                },
                phase="processing_source_files",
                phase_label="Processing source files",
                message=_progress_message("Processed", done_files, total_files, total_known),
                recent_errors=stream_result.errors,
            )
        _announce_new_documents(stream_result.processed_document_ids)

    def _on_extraction_progress(
        filename: str,
        progress: dict[str, Any],
        stream_result: SyncResult,
    ) -> None:
        nonlocal last_extraction_progress_at
        if progress.get("kind") == "file_transfer":
            if progress.get("terminal") is True:
                update_job(job_id, result_details={"active_file_transfer": None})
                return
            now = time.monotonic()
            completed = int(progress.get("bytes_completed") or 0)
            total = int(progress.get("bytes_total") or 0)
            if (
                completed != total
                and now - last_extraction_progress_at < pipeline_node_progress_update_min_seconds
            ):
                return
            last_extraction_progress_at = now
            phase = str(progress.get("status") or "Transferring file")
            processed, skipped, failed, count = _file_counts(stream_result)
            details = {
                "filename": filename,
                "phase": phase,
                "bytes_completed": completed,
                "bytes_total": total,
            }
            update_job(
                job_id,
                processed_files=processed,
                skipped_files=skipped,
                failed_files=failed,
                total_files=count,
                result_details={
                    "phase": "transferring_source_file",
                    "phase_label": phase,
                    "current": completed,
                    "total": total,
                    "active_file_transfer": details,
                },
            )
            update_pipeline_connector_progress(
                job_id=job_id,
                dispatch_context=dispatch_context,
                counts={
                    "total_files": count,
                    "processed_files": processed,
                    "skipped_files": skipped,
                    "failed_files": failed,
                    "current": completed,
                    "total": total,
                },
                phase="transferring_source_file",
                phase_label=phase,
                message=f"{phase}: {filename} ({completed} of {total} bytes)",
            )
            return
        if progress.get("terminal") is True:
            active_extractions.pop(filename, None)
            update_job(
                job_id,
                result_details={"active_extractions": list(active_extractions.values())},
            )
            return
        active_extractions[filename] = {
            "filename": filename,
            "pages_completed": int(progress.get("pages_completed") or 0),
            "page_count": int(progress.get("page_count") or 0),
            "status": str(progress.get("status") or "extracting"),
        }
        now = time.monotonic()
        pages_completed = sum(item["pages_completed"] for item in active_extractions.values())
        pages_total = sum(item["page_count"] for item in active_extractions.values())
        if (
            pages_completed != pages_total
            and now - last_extraction_progress_at < pipeline_node_progress_update_min_seconds
        ):
            return
        last_extraction_progress_at = now
        processed_files, skipped_files, failed_files, total_files = _file_counts(stream_result)
        extraction_details = list(active_extractions.values())
        update_job(
            job_id,
            processed_files=processed_files,
            skipped_files=skipped_files,
            failed_files=failed_files,
            total_files=total_files,
            result_details={
                "phase": "extracting_document_pages",
                "phase_label": "Extracting document pages",
                "status_message": None,
                "current": pages_completed,
                "total": pages_total,
                "active_extractions": extraction_details,
                "processed_document_ids": [
                    str(document_id) for document_id in sorted(cumulative_processed_document_ids)
                ],
            },
        )
        update_pipeline_connector_progress(
            job_id=job_id,
            dispatch_context=dispatch_context,
            counts={
                "total_files": total_files,
                "processed_files": processed_files,
                "skipped_files": skipped_files,
                "failed_files": failed_files,
                "extraction_pages_completed": pages_completed,
                "extraction_pages_total": pages_total,
                "status_message": None,
            },
            phase="extracting_document_pages",
            phase_label="Extracting document pages",
            message=f"Extracted {pages_completed} of {pages_total} active document pages",
        )

    set_cancel_checker = getattr(source, "set_cancel_checker", None)
    if callable(set_cancel_checker):
        set_cancel_checker(should_cancel)

    reader = StreamReader(
        source=source,
        connector=connector_snapshot,
        pipeline=pipeline,
        session_factory=session_factory,
        loop=loop,
        should_cancel=should_cancel,
        on_listing_progress=_on_listing_progress,
        on_file_progress=_on_file_progress,
        on_extraction_progress=_on_extraction_progress,
        reprocess=reprocess,
    )

    def _pipeline_ops_factory_for(stream_name: str) -> Callable[[int], Any]:
        def _factory(total_items: int) -> Any:
            return PipelineOps(
                session_factory,
                project_id,
                f"{connector_snapshot.connector_type}_sync:{stream_name}",
                total_items=total_items,
                job_id=job_id,
            )

        return _factory

    sync_result = SyncResult()
    for index, stream in enumerate(streams):
        on_last_stream = index == len(streams) - 1
        if should_cancel():
            raise SyncCancelledError(processed_so_far=sync_result.processed)
        stream_result = loop.run_until_complete(
            reader.read_stream(stream, _pipeline_ops_factory_for(stream.name))
        )
        sync_result.add_stream(stream_result)
        running_aggregate.add_stream(stream_result)

    finalize_details = source.finalize_sync(
        session_factory=session_factory,
        connector=connector_snapshot,
        processed_document_ids=sync_result.processed_document_ids,
    )
    cumulative_processed_document_ids.update(sync_result.processed_document_ids)
    if sync_result.pending_stream_states:
        reader.persist_pending_stream_states(sync_result.pending_stream_states)
    result_details: dict[str, Any] = {}
    result_details["active_extractions"] = []
    if sync_result.reconciliation:
        result_details["reconciliation"] = sync_result.reconciliation
    if cumulative_processed_document_ids:
        result_details["processed_document_ids"] = [
            str(document_id) for document_id in sorted(cumulative_processed_document_ids)
        ]
    if finalize_details:
        result_details.update(finalize_details)
    record_skipped_items(source, result_details)
    chosen_names = getattr(source, "chosen_names", None)
    if chosen_names:
        result_details["chosen_names"] = dict(chosen_names)

    if sync_result.processed_document_ids:
        _announce_new_documents(sync_result.processed_document_ids)

    return ConnectorSyncRunResult(
        sync_result=sync_result,
        result_details=result_details,
        cumulative_processed_document_ids=cumulative_processed_document_ids,
        prior_document_count=prior_document_count,
    )
