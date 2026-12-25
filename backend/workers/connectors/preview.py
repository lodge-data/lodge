"""Connector preview worker runner."""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

logger = logging.getLogger(__name__)


def run_connector_preview(
    preview_id: str,
    connector_id: str,
    *,
    refresh_settings: Callable[[], None],
    get_session: Callable[[], Any],
    get_loop: Callable[[], Any],
    listing_progress_update_every_files: int,
    listing_progress_update_min_seconds: float,
) -> None:
    """Compute a sync preview for any registered connector source."""

    from typing import Optional

    from backend.core.connectors.preview import compute_preview
    from backend.core.connectors.security.accounts import load_connector_credentials
    from backend.core.connectors.sources import Source, SourceRegistry, SyncMode
    from backend.models.assets.sync_previews import ConnectorSyncPreview
    from backend.models.connectors.configs import ConnectorConfig

    pid = uuid.UUID(preview_id)
    cid = uuid.UUID(connector_id)
    refresh_settings()

    source: Optional[Source] = None

    try:
        with get_session() as session:
            preview = session.get(ConnectorSyncPreview, pid)
            if preview is None:
                logger.error("Preview %s not found", pid)
                return
            connector = session.get(ConnectorConfig, cid)
            if connector is None:
                preview.status = "failed"
                preview.error_message = "Connector not found"
                preview.completed_at = datetime.now(timezone.utc)
                session.add(preview)
                session.commit()
                return
            preview.status = "running"
            preview.started_at = datetime.now(timezone.utc)
            session.add(preview)
            session.commit()

            credentials = load_connector_credentials(
                session, connector, actor_id=preview.requested_by
            )
            connector_config_json = dict(connector.config_json or {})
            connector_snapshot = connector
            session.expunge(connector_snapshot)

        source_cls = SourceRegistry.get(connector_snapshot.connector_type)
        source = source_cls(credentials=credentials, config=connector_config_json)
        source.bind_runtime(session_factory=get_session, connector=connector_snapshot)
        streams = source.streams()
        if not streams:
            raise RuntimeError(
                f"Source {connector_snapshot.connector_type!r} returned zero streams"
            )

        loop = get_loop()
        first_stream = streams[0]
        if first_stream.state_mode == "internal":
            result = loop.run_until_complete(
                source.preview_sync(
                    session_factory=get_session,
                    connector=connector_snapshot,
                    streams=streams,
                )
            )
        else:

            async def _collect_file_stream() -> list:
                files_list: list = []
                last_listing_count = 0
                last_listing_update_at = 0.0

                def _record_listing_progress(force: bool = False) -> None:
                    nonlocal last_listing_count, last_listing_update_at
                    files_seen = len(files_list)
                    now = time.monotonic()
                    should_emit = (
                        force
                        or files_seen == 1
                        or files_seen - last_listing_count >= listing_progress_update_every_files
                        or now - last_listing_update_at >= listing_progress_update_min_seconds
                    )
                    if not should_emit:
                        return
                    last_listing_count = files_seen
                    last_listing_update_at = now
                    with get_session() as session:
                        preview = session.get(ConnectorSyncPreview, pid)
                        if preview is None or preview.status != "running":
                            return
                        preview.result = {
                            "status": "listing_source_files",
                            "files_seen": files_seen,
                        }
                        session.add(preview)
                        session.commit()

                async for record in first_stream.read_records(
                    sync_mode=SyncMode.FULL_REFRESH, stream_state=None
                ):
                    if record.file_info is None:
                        continue
                    files_list.append(record.file_info)
                    _record_listing_progress()
                _record_listing_progress(force=True)
                return files_list

            files_list = loop.run_until_complete(_collect_file_stream())
            with get_session() as session:
                result = compute_preview(session, connector_snapshot, files_list)

        with get_session() as session:
            preview = session.get(ConnectorSyncPreview, pid)
            if preview is not None:
                preview.status = "complete"
                preview.completed_at = datetime.now(timezone.utc)
                preview.result = result
                session.add(preview)
                session.commit()
        logger.info("Preview %s complete", pid)

    except Exception as exc:
        from backend.core.connectors.jobs.dispatch import categorize_connector_error

        error = categorize_connector_error(exc, source=source)
        kind = error.kind
        logger.warning("Preview %s failed: %s (%s)", pid, type(exc).__name__, kind)
        detail = (
            f"{type(exc).__name__} ({kind}): {error.message}"
            if error.message
            else f"{type(exc).__name__} ({kind})"
        )
        try:
            with get_session() as session:
                preview = session.get(ConnectorSyncPreview, pid)
                if preview is not None:
                    preview.status = "failed"
                    preview.completed_at = datetime.now(timezone.utc)
                    preview.error_message = detail
                    session.add(preview)
                    session.commit()
        except Exception:
            logger.exception("Failed to record preview failure for %s", pid)
