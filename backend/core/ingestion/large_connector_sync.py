"""Import one large connector file without buffering it in application memory."""

from __future__ import annotations

import asyncio
import fcntl
import logging
import os
import shutil
import tempfile
import time
import uuid
from contextlib import asynccontextmanager
from typing import Any, Callable

from sqlalchemy import select
from sqlmodel import col

from backend.core.connectors.lineage import emit_connector_output_lineage
from backend.core.connectors.runtime.stream_reader_errors import SyncCancelledError
from backend.core.files.persistence import file_blob_key
from backend.core.ingestion.connector_files import upsert_connector_file
from backend.core.ingestion.connector_staging_owner import (
    create_owner,
    discard_owner,
    record_pending_scan,
    record_scan_allocation,
    require_owner,
)
from backend.core.ingestion.large_connector_file import stage_connector_file
from backend.models.file_asset import FileAsset
from backend.modules.assets import AssetKind
from backend.modules.object_storage import get_object_storage, project_storage_scope
from backend.modules.object_storage.cleanup import delete_written_keys

logger = logging.getLogger(__name__)


@asynccontextmanager
async def _large_file_slot(should_cancel, on_progress, size):
    """Reserve the replica's temporary disk across workers and concurrent syncs."""
    path = os.path.join(tempfile.gettempdir(), "lodge-large-connector.lock")
    fd = os.open(path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        waiting_reported = False
        while True:
            if should_cancel is not None and should_cancel():
                raise SyncCancelledError()
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if on_progress is not None and not waiting_reported:
                    on_progress(
                        {
                            "kind": "file_transfer",
                            "status": "Waiting for transfer space",
                            "bytes_completed": 0,
                            "bytes_total": size,
                        }
                    )
                    waiting_reported = True
                await asyncio.sleep(1)
        yield
    finally:
        os.close(fd)


async def handle_large_file(
    *,
    file_info: Any,
    provider: Any,
    connector: Any,
    pipeline: Any,
    session_factory: Callable,
    should_cancel: Callable[[], bool] | None,
    on_progress: Callable[[dict[str, Any]], None] | None,
) -> Any:
    from backend.config import settings
    from backend.core.ingestion.categories import classify
    from backend.core.ingestion.handlers import HandlerResult, _connector_file_metadata
    from backend.core.ingestion.large_file_policy import large_file_block_reason

    if file_info.size <= settings.max_upload_bytes:
        return None
    reason = large_file_block_reason(
        file_info.size, file_info.content_hash, connector.connector_type
    )
    supports_large = connector.connector_type == "google_drive" and callable(
        getattr(provider, "_get_service", None)
    )
    if reason is not None:
        return HandlerResult(status="skipped", error=reason)
    if not supports_large:
        return HandlerResult(status="failed", error="This connection cannot stream the source file")
    title = file_info.name or file_info.path
    metadata = {
        **_connector_file_metadata(file_info),
        "source": "connector_file_asset",
        "source_path": file_info.path,
        "data_category": classify(file_info.mime_type, title),
        "provider_content_hash": file_info.content_hash,
        "connector_config_id": str(connector.id),
        "registered_without_download": False,
        "stored_as_generic_file": True,
    }
    async with _large_file_slot(should_cancel, on_progress, file_info.size):
        file_id = await import_large_connector_file(
            file_info=file_info,
            provider=provider,
            connector=connector,
            pipeline=pipeline,
            session_factory=session_factory,
            metadata=metadata,
            should_cancel=should_cancel,
            on_progress=on_progress,
        )
    return HandlerResult(status="processed", file_id=file_id)


async def import_large_connector_file(
    *,
    file_info: Any,
    provider: Any,
    connector: Any,
    pipeline: Any,
    session_factory: Callable,
    metadata: dict[str, Any],
    should_cancel: Callable[[], bool] | None,
    on_progress: Callable[[dict[str, Any]], None] | None,
) -> Any:
    loop = asyncio.get_running_loop()
    last_report = 0.0
    last_cancel_check = 0.0
    cancelled = False

    def is_cancelled() -> bool:
        nonlocal last_cancel_check, cancelled
        now = time.monotonic()
        if not cancelled and should_cancel is not None and now - last_cancel_check >= 1:
            last_cancel_check = now
            cancelled = bool(should_cancel())
        return cancelled

    def checkpoint(phase: str, count: int) -> None:
        nonlocal last_report
        if is_cancelled():
            raise SyncCancelledError()
        now = time.monotonic()
        if on_progress is not None and (now - last_report >= 1 or count == file_info.size):
            last_report = now
            label = {
                "transferring_to_scanner": "Preparing safety check",
                "waiting_for_scan": "Waiting for safety check",
                "scan_complete": "Safety check complete",
                "scanning": "Checking file safety",
                "saving": "Saving checked file",
            }.get(phase, phase)
            loop.call_soon_threadsafe(
                on_progress,
                {
                    "kind": "file_transfer",
                    "status": label,
                    "bytes_completed": count,
                    "bytes_total": file_info.size,
                },
            )

    if shutil.disk_usage(tempfile.gettempdir()).free < file_info.size + 1024**3:
        raise OSError("Insufficient temporary space for the complete source file")
    storage = getattr(pipeline, "object_storage", None) or get_object_storage()

    from backend.core.connectors.providers.google_drive.download import verify_drive_file_selection

    def verify_selection() -> None:
        def check_cancelled() -> None:
            if is_cancelled():
                raise SyncCancelledError()

        verify_drive_file_selection(
            provider._get_service(),
            file_info.path,
            expected_size=file_info.size,
            expected_md5=file_info.content_hash,
            config=connector.config_json or {},
            checkpoint=check_cancelled,
        )

    await asyncio.to_thread(verify_selection)
    with tempfile.TemporaryFile() as source:
        from googleapiclient.http import MediaIoBaseDownload

        from backend.core.connectors.providers.google_drive.download import download_drive_file_to

        def download() -> str:
            return download_drive_file_to(
                provider._get_service(),
                file_info.path,
                source,
                expected_size=file_info.size,
                expected_md5=file_info.content_hash,
                downloader_cls=MediaIoBaseDownload,
                checkpoint=lambda count: checkpoint("Downloading source", count),
            )

        digest = await asyncio.to_thread(download)
        key = file_blob_key(project_id=connector.project_id, file_id=uuid.uuid4())
        owner_id = create_owner(session_factory, connector, file_info, key)
        try:
            staged = await asyncio.to_thread(
                stage_connector_file,
                source,
                size=file_info.size,
                digest=digest,
                project_id=connector.project_id,
                tenant_id=connector.tenant_id,
                content_type=file_info.mime_type or "application/octet-stream",
                storage=storage,
                checkpoint=checkpoint,
                cancelled=is_cancelled,
                destination_key=key,
                on_scan_pending=lambda proof: record_pending_scan(
                    session_factory, owner_id, connector.project_id, connector.tenant_id, key, proof
                ),
                on_scan_allocated=lambda name: record_scan_allocation(
                    session_factory, owner_id, connector.project_id, connector.tenant_id, key, name
                ),
            )
        except BaseException as exc:
            # A cancelled asyncio task cannot stop its worker thread. Keep
            # the durable owner until retention can safely reclaim its bytes.
            if isinstance(exc, asyncio.CancelledError):
                raise
            try:
                discard_owner(session_factory, owner_id, connector, key, storage)
            except Exception:
                logger.exception("Could not release failed connector staging; retention will retry")
            raise

    used = False
    try:
        await asyncio.to_thread(verify_selection)
        checkpoint("Registering file", file_info.size)
        with session_factory() as session:
            owner = require_owner(session, owner_id, connector.project_id, connector.tenant_id, key)
            file = upsert_connector_file(
                session,
                project_id=connector.project_id,
                tenant_id=connector.tenant_id,
                connector_id=connector.id,
                source_path=file_info.path,
                data=staged,
                filename=file_info.name or file_info.path,
                content_type=file_info.mime_type or "application/octet-stream",
                name=file_info.name or file_info.path,
                metadata={**metadata, "content_hash": digest},
                object_storage=storage,
            )
            file_id = file.id
            used = file.blob_key == staged.key
            emit_connector_output_lineage(
                session,
                connector_config_id=connector.id,
                project_id=connector.project_id,
                downstream_kind=AssetKind.FILE,
                downstream_id=file_id,
                source_path=file_info.path,
                source_filename=file_info.name or file_info.path,
            )
            if should_cancel is not None and should_cancel():
                raise SyncCancelledError()
            if not used:
                with project_storage_scope(connector.tenant_id, connector.project_id):
                    delete_written_keys(storage, [key])
            session.delete(owner)
            session.commit()
    except BaseException:
        # An interrupted commit can succeed despite returning an error. Only
        # delete the staged bytes when a fresh read proves no asset uses them.
        try:
            with session_factory() as session:
                used = (
                    session.execute(
                        select(FileAsset).where(
                            FileAsset.project_id == connector.project_id,
                            FileAsset.tenant_id == connector.tenant_id,
                            col(FileAsset.blob_key) == staged.key,
                        )
                    ).first()
                    is not None
                )
        except Exception:
            logger.exception("Could not determine whether connector bytes were committed")
            used = True
        if not used:
            try:
                discard_owner(session_factory, owner_id, connector, key, storage)
            except Exception:
                logger.exception("Could not release connector staging; retention will retry")
        raise
    return file_id
