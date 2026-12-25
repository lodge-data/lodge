"""Internal cursor-state branch for StreamReader."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import Any, Callable

from backend.core.connectors.runtime.stream_reader_errors import SyncCancelledError
from backend.core.connectors.runtime.sync_result import SyncResult
from backend.core.connectors.sources.base import Stream, SyncMode

logger = logging.getLogger(__name__)


class InternalStreamReaderMixin:
    _source: Any
    _connector: Any
    _pipeline: Any
    _session_factory: Callable[[], Any]
    _should_cancel: Callable[[], bool] | None
    _on_file_progress: Callable[[SyncResult], None] | None

    async def _read_internal_state_stream(
        self,
        stream: Stream,
        pipeline_ops_factory: Callable[[int], Any],
    ) -> SyncResult:
        """Read an internal-state stream with per-record cursor persistence."""
        from backend.config import settings
        from backend.core.connectors.ingesters.record_ingester import ingest_record

        current_state = self._load_stream_state(stream.name)
        source_path = self._source.materialized_source_path(stream)
        defer_state_persistence = source_path is not None
        forced_bootstrap = self._should_force_transaction_bootstrap(
            stream,
            current_state,
            source_path,
        )
        if forced_bootstrap:
            current_state = {}
        checkpoint_every = max(1, settings.connector_stream_checkpoint_every)

        result = SyncResult()
        if forced_bootstrap:
            result.reconciliation["transaction_bootstrap_full_refresh"] = 1
        records_since_checkpoint = 0
        emit_documents = getattr(stream, "emit_documents", True)

        try:
            async for record in stream.read_records(
                sync_mode=SyncMode.INCREMENTAL, stream_state=current_state
            ):
                if self._should_cancel is not None and self._should_cancel():
                    if not defer_state_persistence and records_since_checkpoint > 0:
                        self._persist_stream_state(stream.name, current_state)
                    elif defer_state_persistence and result.files_found > 0:
                        result.pending_stream_states[stream.name] = dict(current_state)
                    raise SyncCancelledError(processed_so_far=result.processed)

                result.files_found += 1
                if emit_documents:
                    ingest_result = await ingest_record(
                        record=record,
                        stream=stream,
                        connector=self._connector,
                        pipeline=self._pipeline,
                        session_factory=self._session_factory,
                    )
                    if ingest_result.status == "processed":
                        result.processed += 1
                        if ingest_result.document_id is not None:
                            result.processed_document_ids.append(ingest_result.document_id)
                    elif ingest_result.status == "skipped":
                        result.skipped += 1
                    else:
                        result.failed += 1
                        if ingest_result.error:
                            result.errors.append(f"{stream.name}: {ingest_result.error}")
                else:
                    if record.data.get("status") == "error":
                        result.failed += 1
                        error = record.data.get("error")
                        if error:
                            result.errors.append(f"{stream.name}: {error}")
                    elif record.data.get("status") == "skipped":
                        result.skipped += 1
                    else:
                        result.processed += 1

                current_state = stream.get_updated_state(current_state, record.data)
                records_since_checkpoint += 1
                if records_since_checkpoint >= checkpoint_every:
                    if not defer_state_persistence:
                        self._persist_stream_state(stream.name, current_state)
                    records_since_checkpoint = 0

                if self._on_file_progress is not None:
                    try:
                        self._on_file_progress(result)
                    except Exception:
                        logger.exception(
                            "on_file_progress callback failed for stream %s",
                            stream.name,
                        )
        except SyncCancelledError:
            raise
        except Exception:
            if not defer_state_persistence and records_since_checkpoint > 0:
                self._persist_stream_state(stream.name, current_state)
            raise

        if defer_state_persistence and result.files_found > 0:
            result.pending_stream_states[stream.name] = dict(current_state)
        elif records_since_checkpoint > 0:
            self._persist_stream_state(stream.name, current_state)

        with pipeline_ops_factory(result.files_found) as ops:
            ops.update_progress(
                processed=result.processed,
                skipped=result.skipped,
                failed=result.failed,
            )
            ops.update_metrics(result.metrics_dict())

        logger.info(
            "Internal-state stream %s read complete: %d processed, %d skipped, %d failed",
            stream.name,
            result.processed,
            result.skipped,
            result.failed,
        )
        return result

    def _should_force_transaction_bootstrap(
        self,
        stream: Stream,
        current_state: dict[str, Any],
        source_path: str | None,
    ) -> bool:
        """Return True when a legacy materialized table needs full bootstrap."""
        if not current_state:
            return False

        if source_path is None:
            return False

        from sqlmodel import select

        from backend.models.tables.data_tables import DataTable

        with self._session_factory() as session:
            existing = session.scalars(
                select(DataTable).where(
                    DataTable.project_id == self._connector.project_id,
                    DataTable.connector_config_id == self._connector.id,
                    DataTable.source_path == source_path,
                    DataTable.archived_at.is_(None),  # type: ignore[union-attr]
                )
            ).first()

        if existing is not None and existing.live_transaction_id is not None:
            return False

        logger.warning(
            "Connector %s stream %s has materialized source_path %s without a "
            "transaction-backed active DataTable and non-empty cursor state; forcing full-refresh "
            "transaction bootstrap",
            self._connector.id,
            stream.name,
            source_path,
        )
        return True

    def persist_pending_stream_states(
        self,
        pending_stream_states: dict[str, dict[str, Any]],
    ) -> None:
        """Persist stream cursors after source finalization succeeds."""
        for stream_name, state in pending_stream_states.items():
            self._persist_stream_state(stream_name, state)

    def _load_stream_state(self, stream_name: str) -> dict[str, Any]:
        """Read the persisted cursor for (connector_id, stream_name)."""
        from backend.models.connectors.stream_states import ConnectorStreamState

        with self._session_factory() as session:
            row = session.get(
                ConnectorStreamState,
                (self._connector.id, stream_name),
            )
            return dict(row.state_json) if row is not None else {}

    def _persist_stream_state(self, stream_name: str, state: dict[str, Any]) -> None:
        """UPSERT the stream's cursor state. Fire-and-forget on failure."""
        from backend.models.connectors.stream_states import ConnectorStreamState

        try:
            with self._session_factory() as session:
                row = session.get(
                    ConnectorStreamState,
                    (self._connector.id, stream_name),
                )
                if row is None:
                    row = ConnectorStreamState(
                        connector_id=self._connector.id,
                        stream_name=stream_name,
                        state_json=dict(state),
                        updated_at=datetime.now(timezone.utc),
                    )
                    session.add(row)
                else:
                    row.state_json = dict(state)
                    row.updated_at = datetime.now(timezone.utc)
                    session.add(row)
                session.commit()
        except Exception:
            logger.exception(
                "Failed to persist stream state for %s.%s",
                self._connector.id,
                stream_name,
            )
