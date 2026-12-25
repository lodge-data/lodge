"""External file-state branch for StreamReader."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any, Callable

from backend.core.connectors.runtime.concurrent_files import process_indexed_files
from backend.core.connectors.runtime.configured_items import fail_if_override_files_unlisted
from backend.core.connectors.runtime.file_progress import FileProgressReporter
from backend.core.connectors.runtime.reconcile_metadata import (
    connector_file_metadata,
    folder_metadata_changed,
)
from backend.core.connectors.runtime.stream_reader_errors import SyncCancelledError
from backend.core.connectors.runtime.sync_result import SyncResult
from backend.core.connectors.sources.base import Stream, SyncMode
from backend.core.ingestion.codex_pdf_contract import codex_vision_policy
from backend.core.ingestion.codex_pdf_extraction import CodexVisionExtractionCancelled
from backend.core.ingestion.extraction_capacity import extraction_capacity
from backend.core.ingestion.source_blobs import writable_document

if TYPE_CHECKING:
    from backend.core.ingestion.categories import DataCategory, IngestMode
    from backend.core.ops.runner import PipelineOps
    from backend.models.documents.documents import Document

logger = logging.getLogger(__name__)


class ExternalStreamReaderMixin:
    _source: Any
    _connector: Any
    _pipeline: Any
    _session_factory: Callable[[], Any]
    _should_cancel: Callable[[], bool] | None
    _on_listing_progress: Callable[[SyncResult], None] | None
    _on_file_progress: Callable[[SyncResult], None] | None
    _on_extraction_progress: Callable[[str, dict[str, Any], SyncResult], None] | None

    async def _read_external_state_stream(
        self,
        stream: Stream,
        pipeline_ops_factory: Callable[[int], Any],
    ) -> SyncResult:
        """Read a full-refresh file stream and dispatch changed files."""
        import backend.core.connectors.runtime.stream_reader as stream_reader_surface
        from backend.core.ingestion.categories import (
            ALL_CATEGORIES,
            classify,
            merge_with_defaults,
            normalize_ingest_overrides,
            resolve_ingest_mode_with_overrides,
        )
        from backend.core.ingestion.handlers import HANDLERS
        from backend.core.ingestion.structured_tables import structured_group_summaries

        connector_config = self._connector.config_json or {}
        ingest_config = merge_with_defaults(connector_config.get("ingest"))
        ingest_overrides = normalize_ingest_overrides(connector_config.get("ingest_overrides"))

        result = SyncResult()
        stream.set_should_cancel(self._should_cancel)
        files_list: list[Any] = []
        try:
            async for record in stream.read_records(
                sync_mode=SyncMode.FULL_REFRESH, stream_state=None
            ):
                if self._should_cancel is not None and self._should_cancel():
                    raise SyncCancelledError(processed_so_far=result.processed)
                if record.file_info is None:
                    continue
                files_list.append(record.file_info)
                result.files_found += 1
                if self._on_listing_progress is not None:
                    try:
                        self._on_listing_progress(result)
                    except Exception:
                        logger.exception(
                            "on_listing_progress callback failed for stream %s",
                            stream.name,
                        )
        except asyncio.CancelledError as exc:
            raise SyncCancelledError(processed_so_far=result.processed) from exc
        result.listing_complete = True
        fail_if_override_files_unlisted(
            self._source, self._connector, self._session_factory, (fi.path for fi in files_list)
        )
        structured_group_summaries(files_list)

        with self._session_factory() as session:
            existing_index = stream_reader_surface.build_existing_doc_index(
                session,
                self._connector.project_id,
                self._connector.id,
            )
        file_states: dict[str, str] = {
            fi.path: stream_reader_surface.compute_file_state(fi, existing_index)
            for fi in files_list
        }
        if getattr(self, "_reprocess", False):
            file_states = {
                path: "modified" if state == "unchanged" else state
                for path, state in file_states.items()
            }

        result.reconciliation = self._reconcile_connector_documents(files_list, existing_index)
        result.per_category = {
            cat: {"processed": 0, "skipped": 0, "failed": 0} for cat in ALL_CATEGORIES
        }

        with pipeline_ops_factory(len(files_list)) as ops:
            start_idx = ops.start_index
            extraction_policy = codex_vision_policy(connector_config.get("document_extraction"))
            concurrency = extraction_policy.parallel_pages if extraction_policy.enabled else 1

            async def _process(_index: int, file_info: Any) -> None:
                if self._should_cancel is not None and self._should_cancel():
                    ops.update_metrics(result.metrics_dict())
                    raise SyncCancelledError(processed_so_far=result.processed)
                await self._process_one_file(
                    file_info=file_info,
                    ingest_config=ingest_config,
                    ingest_overrides=ingest_overrides,
                    file_states=file_states,
                    handlers=HANDLERS,
                    classify=classify,
                    resolve_mode=resolve_ingest_mode_with_overrides,
                    ops=ops,
                    result=result,
                )
                if self._on_file_progress is not None:
                    try:
                        self._on_file_progress(result)
                    except Exception:
                        logger.exception(
                            "on_file_progress callback failed for stream %s",
                            stream.name,
                        )

            def _on_complete(next_index: int) -> None:
                ops.checkpoint(next_index)
                ops.update_progress(
                    processed=result.processed,
                    skipped=result.skipped,
                    failed=result.failed,
                )

            with extraction_capacity(concurrency):
                await process_indexed_files(
                    files_list,
                    start_index=start_idx,
                    concurrency=concurrency,
                    process_item=_process,
                    on_item_complete=_on_complete,
                )

            ops.update_metrics(result.metrics_dict())

        logger.info(
            "Stream %s read complete: %d processed, %d skipped, %d failed",
            stream.name,
            result.processed,
            result.skipped,
            result.failed,
        )
        return result

    def _reconcile_connector_documents(
        self,
        files_list: list[Any],
        existing_index: dict[str, Any],
    ) -> dict[str, int]:
        """Reconcile provider full-list state with connector-owned Documents."""
        from sqlmodel import select

        import backend.core.connectors.runtime.stream_reader as stream_reader_surface
        from backend.core.ontology.branch_scope import visible_scoped_row_or_none
        from backend.models.documents.documents import Document

        counts = {
            "metadata_updated": 0,
            "renamed": 0,
            "moved": 0,
            "provider_id_changed": 0,
            "restored": 0,
            "archived_missing": 0,
            "archive_held_for_skipped_items": 0,
        }
        # A listing that skipped a chosen folder or file is not the full list,
        # so a document missing from it may only be unreadable for now. Archive
        # nothing until a sync reads the whole selection again.
        hold_archive = bool(self._source.skipped_items)
        seen_doc_ids: set[Any] = set()
        now = datetime.now(timezone.utc)

        with self._session_factory() as session:
            for file_info in files_list:
                entry = stream_reader_surface.find_existing_doc_entry(
                    file_info,
                    existing_index,
                )
                if entry is None or entry.get("connector_config_id") != self._connector.id:
                    continue
                doc = visible_scoped_row_or_none(session, Document, entry["id"])
                if doc is None:
                    continue
                seen_doc_ids.add(doc.id)
                reconciled = self._reconcile_seen_document(session, doc, file_info, counts, now)
                if reconciled is not None:
                    # Reconciliation may have produced a branch working copy;
                    # its id is what the archive sweep below will see, so mark
                    # that id seen or the sweep would archive what it just fixed.
                    seen_doc_ids.add(reconciled.id)

            connector_docs = session.exec(
                select(Document).where(
                    Document.project_id == self._connector.project_id,
                    Document.connector_config_id == self._connector.id,
                )
            ).all()
            for doc in connector_docs:
                if (
                    doc.project_id != self._connector.project_id
                    or doc.connector_config_id != self._connector.id
                ):
                    continue
                if (
                    doc.id in seen_doc_ids
                    or doc.archived_at is not None
                    or doc.deleted_at is not None
                ):
                    continue
                if hold_archive:
                    counts["archive_held_for_skipped_items"] += 1
                    continue
                writable = writable_document(session, doc.id)
                if writable is None:
                    continue
                writable.archived_at = now
                writable.updated_at = now
                session.add(writable)
                counts["archived_missing"] += 1

            if any(counts.values()):
                session.commit()

        return {key: value for key, value in counts.items() if value}

    def _reconcile_seen_document(
        self,
        session: Any,
        doc: "Document",
        file_info: Any,
        counts: dict[str, int],
        now: datetime,
    ) -> "Document | None":
        """Apply provider-side renames/moves/restores, returning the row written.

        The decision of what changed is taken against ``doc`` before anything
        is written, because reconciliation walks every file the connector
        knows about: copying an inherited row for each one would fill a branch
        with edits nobody made.
        """

        new_title = file_info.name or file_info.path
        old_metadata = doc.extra_metadata if isinstance(doc.extra_metadata, dict) else {}
        new_metadata = connector_file_metadata(file_info)

        path_changed = doc.source_path != file_info.path
        renamed = doc.title != new_title
        moved = folder_metadata_changed(old_metadata, new_metadata)
        metadata_changed = old_metadata != new_metadata
        restored = doc.archived_at is not None and doc.deleted_at is None
        if not (path_changed or renamed or moved or metadata_changed or restored):
            return None

        writable = writable_document(session, doc.id)
        if writable is None:
            return None
        if path_changed:
            writable.source_path = file_info.path
            counts["provider_id_changed"] += 1
        if renamed:
            writable.title = new_title
            counts["renamed"] += 1
        if moved:
            counts["moved"] += 1
        if metadata_changed:
            writable.extra_metadata = new_metadata
        if restored:
            writable.archived_at = None
            counts["restored"] += 1
        writable.updated_at = now
        counts["metadata_updated"] += 1
        session.add(writable)
        return writable

    async def _process_one_file(
        self,
        *,
        file_info: Any,
        ingest_config: dict["DataCategory", "IngestMode"],
        ingest_overrides: dict[str, dict[str, dict[str, str]]],
        file_states: dict[str, str],
        handlers: Any,
        classify: Callable[[str, str], "DataCategory"],
        resolve_mode: Callable[
            [
                dict["DataCategory", "IngestMode"],
                dict[str, dict[str, dict[str, str]]],
                Any,
                "DataCategory",
            ],
            tuple["IngestMode", dict[str, str] | None],
        ],
        ops: "PipelineOps",
        result: SyncResult,
    ) -> None:
        """Dispatch one file through the category/handler pipeline."""
        display_name = file_info.name or file_info.path
        category = classify(file_info.mime_type, file_info.name)
        mode, override_route = resolve_mode(ingest_config, ingest_overrides, file_info, category)

        if mode == "off":
            self._record_skip(
                result, category=category, reason="category_off", bytes_count=file_info.size
            )
            details: dict[str, Any] = {"category": category, "reason": "category_off"}
            if override_route:
                details["override"] = override_route
            ops.log_decision(
                display_name,
                "skipped",
                details=details,
                reasoning=f"category={category} mode=off",
            )
            return

        state = file_states.get(file_info.path, "new")
        if state in ("unchanged", "skipped_permanent"):
            self._record_skip(result, category=category, reason=state, bytes_count=file_info.size)
            details = {"category": category, "reason": state}
            if override_route:
                details["override"] = override_route
            ops.log_decision(
                display_name,
                "skipped",
                details=details,
                reasoning=f"dedup state={state}",
            )
            return

        handler = handlers.get((category, mode))
        if handler is None:
            result.failed += 1
            result.per_category[category]["failed"] += 1
            details = {"category": category, "mode": mode, "reason": "no_handler"}
            if override_route:
                details["override"] = override_route
            ops.log_decision(
                display_name,
                "failed",
                details=details,
                reasoning=f"No handler registered for ({category}, {mode})",
            )
            ops.log_error(
                display_name,
                f"No handler registered for ({category}, {mode})",
            )
            return

        progress = FileProgressReporter(
            ops, display_name, category, result, self._on_extraction_progress
        )

        try:
            handler_result = await handler.handle(
                file_info=file_info,
                provider=self._source.provider,
                connector=self._connector,
                pipeline=self._pipeline,
                session_factory=self._session_factory,
                should_cancel=self._should_cancel,
                on_extraction_progress=progress.report,
            )
        except Exception as exc:
            from backend.core.connectors.providers.google_drive.download import DriveSelectionError

            if isinstance(exc, SyncCancelledError):
                progress.finish("cancelled")
                raise
            if isinstance(exc, CodexVisionExtractionCancelled):
                progress.finish("cancelled")
                raise SyncCancelledError(processed_so_far=result.processed) from exc
            logger.exception(
                "Handler crashed on %s (category=%s mode=%s)",
                display_name,
                category,
                mode,
            )
            result.failed += 1
            result.per_category[category]["failed"] += 1
            safe_error = str(exc) if isinstance(exc, DriveSelectionError) else type(exc).__name__
            result.errors.append(f"{display_name}: {safe_error}")
            ops.log_error(display_name, str(exc)[:500])
            self._mark_crashed_document_failed(
                file_info=file_info,
                category=category,
                error=f"{type(exc).__name__}: {exc}",
            )
            progress.finish("failed")
            return

        status = handler_result.status
        progress.finish(status)
        if status == "processed":
            result.processed += 1
            result.per_category[category]["processed"] += 1
            if category == "documents" and handler_result.document_id is not None:
                result.processed_document_ids.append(handler_result.document_id)
        elif status == "skipped":
            self._record_skip(
                result,
                category=category,
                reason="handler_skipped",
                bytes_count=file_info.size,
            )
        else:
            result.failed += 1
            result.per_category[category]["failed"] += 1
            if handler_result.error:
                result.errors.append(f"{display_name}: {handler_result.error}")

        details = {
            "category": category,
            "mode": mode,
            "document_id": str(handler_result.document_id) if handler_result.document_id else None,
            "file_id": str(handler_result.file_id) if handler_result.file_id else None,
        }
        if override_route:
            details["override"] = override_route
        ops.log_decision(
            display_name,
            status,
            details=details,
            reasoning=handler_result.error or "",
        )
        if status == "failed" and handler_result.error:
            ops.log_error(display_name, handler_result.error)

    def _mark_crashed_document_failed(
        self,
        *,
        file_info: Any,
        category: str,
        error: str,
    ) -> None:
        if category != "documents":
            return
        try:
            from backend.core.ingestion.document_persistence import mark_staged_document_failed
            from backend.core.ingestion.tracker import find_existing

            with self._session_factory() as session:
                document = find_existing(
                    session,
                    file_info.path,
                    self._connector.project_id,
                )
                mark_staged_document_failed(
                    session=session,
                    document_id=document.id if document is not None else None,
                    processing_error=error,
                )
                session.commit()
        except Exception:
            logger.exception("Could not persist handler failure for %s", file_info.path)

    @staticmethod
    def _record_skip(
        result: SyncResult,
        *,
        category: str,
        reason: str,
        bytes_count: int,
    ) -> None:
        result.skipped += 1
        result.skipped_bytes += max(0, bytes_count)
        result.per_category[category]["skipped"] += 1
        by_reason = result.skipped_bytes_by_category_reason.setdefault(category, {})
        by_reason[reason] = by_reason.get(reason, 0) + max(0, bytes_count)
