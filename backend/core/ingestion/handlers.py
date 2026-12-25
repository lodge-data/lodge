"""Content handlers for connector ingestion.

Each handler claims a `(category, mode)` slot in the registry. The connector
sync worker classifies every incoming file into a category, looks up the
configured mode for that category, and dispatches to the matching handler.

Today there are three handlers:
- DocumentTextHandler: full text extraction (the existing path)
- StructuredTableHandler: spreadsheets -> DataTable + Postgres table
- GenericFileAssetHandler: store non-extracted files as FileAssets

Future OCR/transcription handlers slot into this same registry without
touching the worker dispatch loop.
"""

from __future__ import annotations

import logging
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable, Optional

from sqlmodel import Session

from backend.core.connectors.lineage import emit_connector_output_lineage
from backend.core.ingestion.categories import DataCategory, IngestMode, classify
from backend.core.ingestion.connector_files import upsert_connector_file
from backend.core.ingestion.table_source_path import table_source_path as _table_source_path
from backend.core.ingestion.tracker import compute_hash
from backend.core.storage.base import FileInfo, StorageProvider
from backend.models.connectors.configs import ConnectorConfig
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge

logger = logging.getLogger(__name__)


@dataclass
class HandlerResult:
    """Outcome of handling a single file."""

    status: str  # "processed" | "skipped" | "failed"
    document_id: Optional[uuid.UUID] = None
    file_id: Optional[uuid.UUID] = None
    error: Optional[str] = None


def _connector_file_metadata(file_info: FileInfo) -> dict[str, Any]:
    metadata: dict[str, Any] = {
        "source_id": file_info.path,
        "size_bytes": file_info.size,
        "modified_at": file_info.modified_at.isoformat(),
    }
    if file_info.content_hash:
        metadata["md5"] = file_info.content_hash
    if file_info.folder_path:
        metadata["folder_path"] = file_info.folder_path
    if file_info.provider_ancestry:
        metadata["provider_ancestry"] = [dict(item) for item in file_info.provider_ancestry]
    if file_info.structured_group:
        metadata["structured_group"] = dict(file_info.structured_group)
    if file_info.provider_mime_type:
        metadata["provider_mime_type"] = file_info.provider_mime_type
    if file_info.provider_original_name:
        metadata["provider_original_name"] = file_info.provider_original_name
    return metadata


class ContentHandler(ABC):
    category: DataCategory
    mode: IngestMode

    @abstractmethod
    async def handle(
        self,
        file_info: FileInfo,
        provider: StorageProvider,
        connector: ConnectorConfig,
        pipeline: Any,
        session_factory: Callable[[], Session],
        should_cancel: Callable[[], bool] | None = None,
        on_extraction_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> HandlerResult: ...


class DocumentTextHandler(ContentHandler):
    """Wraps the existing IngestionPipeline.process_file path.

    Downloads bytes, extracts text, chunks, embeds, and persists Document +
    DocumentChunk rows. The connector_config_id is propagated through so the
    Document is linked back to its source.
    """

    category: DataCategory = "documents"
    mode: IngestMode = "extract"

    async def handle(
        self,
        file_info: FileInfo,
        provider: StorageProvider,
        connector: ConnectorConfig,
        pipeline: Any,
        session_factory: Callable[[], Session],
        should_cancel: Callable[[], bool] | None = None,
        on_extraction_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> HandlerResult:
        try:
            data = await provider.read_file(file_info.path)
        except Exception as exc:
            logger.warning(
                "DocumentTextHandler: read_file failed for %s: %s",
                file_info.name,
                exc,
            )
            return HandlerResult(status="failed", error=f"read_file: {exc}")

        # source_path uses the stable provider ID (file_info.path) so a
        # rename in the source doesn't create a duplicate Document. The
        # human-readable name is stored as the title.
        result = await pipeline.process_file(
            filename=file_info.path,
            data=data,
            mime_type=file_info.mime_type,
            project_id=connector.project_id,
            connector_config_id=connector.id,
            title=file_info.name or file_info.path,
            extra_metadata=_connector_file_metadata(file_info),
            document_extraction=(getattr(connector, "config_json", None) or {}).get(
                "document_extraction"
            ),
            should_cancel=should_cancel,
            on_extraction_progress=on_extraction_progress,
        )
        return HandlerResult(
            status=result.status,
            document_id=result.document_id,
            error=result.error,
        )


class StructuredTableHandler(ContentHandler):
    """Parses spreadsheets into queryable Postgres tables.

    Reuses the existing tables/ingest helpers (parse_file +
    create_table_from_dataframe) so the connector path lands in the same
    place as the manual `/api/tables/upload` endpoint. The source workbook
    itself is a File asset; each parsed sheet/table is linked from that File
    by lineage instead of pretending the workbook is a semantic Document.
    """

    category: DataCategory = "spreadsheets"
    mode: IngestMode = "tables"

    async def handle(
        self,
        file_info: FileInfo,
        provider: StorageProvider,
        connector: ConnectorConfig,
        pipeline: Any,
        session_factory: Callable[[], Session],
        should_cancel: Callable[[], bool] | None = None,
        on_extraction_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> HandlerResult:
        del should_cancel, on_extraction_progress
        from backend.config import settings
        from backend.core.ingestion import sheet_positions as positions
        from backend.core.ingestion.structured_tables import parse_file_tables
        from backend.core.tables.ingestion.core import create_table_from_dataframe

        try:
            data = await provider.read_file(file_info.path)
        except Exception as exc:
            logger.warning(
                "StructuredTableHandler: read_file failed for %s: %s",
                file_info.name,
                exc,
            )
            return HandlerResult(status="failed", error=f"read_file: {exc}")

        if not data:
            return HandlerResult(status="skipped", error="empty file")

        # Defend the worker against memory exhaustion from a malicious or
        # accidentally huge spreadsheet. openpyxl/pandas don't stream, so
        # the row/col caps inside parse_file aren't enough on their own.
        if len(data) > settings.max_upload_bytes:
            return HandlerResult(
                status="skipped",
                error=(f"file too large ({len(data)} bytes, limit {settings.max_upload_bytes})"),
            )

        # Stable provider ID for dedup, human name for display.
        source_id = file_info.path
        title = file_info.name or file_info.path
        content_hash = compute_hash(data)

        with session_factory() as session:
            try:
                file_asset = upsert_connector_file(
                    session,
                    project_id=connector.project_id,
                    tenant_id=connector.tenant_id,
                    connector_id=connector.id,
                    source_path=source_id,
                    data=data,
                    filename=title,
                    content_type=file_info.mime_type,
                    name=title,
                    object_storage=getattr(pipeline, "object_storage", None),
                    metadata={
                        **_connector_file_metadata(file_info),
                        "source": "connector_spreadsheet",
                        "source_path": source_id,
                        "data_category": "spreadsheets",
                        "content_hash": content_hash,
                        "connector_config_id": str(connector.id),
                        positions.TABLE_FORMAT_METADATA_KEY: positions.TABLE_FORMAT_VERSION,
                    },
                )
                file_asset_id = file_asset.id
                emit_connector_output_lineage(
                    session,
                    connector_config_id=connector.id,
                    project_id=connector.project_id,
                    downstream_kind=AssetKind.FILE,
                    downstream_id=file_asset_id,
                    source_path=source_id,
                    source_filename=title,
                )
                session.commit()
            except Exception as exc:
                logger.warning(
                    "StructuredTableHandler: register source file failed for %s: %s",
                    title,
                    exc,
                )
                return HandlerResult(status="failed", error=f"record: {exc}")

        try:
            parsed_tables = parse_file_tables(data, title)
        except Exception as exc:
            logger.warning(
                "StructuredTableHandler: parse_file failed for %s: %s",
                title,
                exc,
            )
            return HandlerResult(
                status="failed",
                file_id=file_asset_id,
                error=f"parse: {type(exc).__name__}",
            )
        sheet_rows = positions.workbook_sheet_rows(data)
        tab_ids = await positions.sheet_tabs(provider, file_info) if sheet_rows else []

        with session_factory() as session:
            persisted_file = session.get(type(file_asset), file_asset_id)
            if persisted_file is None:
                return HandlerResult(status="failed", error="source file disappeared")
            file_asset = persisted_file

            created_tables = []
            created_row_total = 0
            for parsed in parsed_tables:
                table_source_path = _table_source_path(
                    source_id,
                    parsed.source_path_suffix,
                )
                df = positions.with_sheet_positions(
                    parsed.dataframe, parsed.sheet_name, sheet_rows, tab_ids
                )
                try:
                    dt = create_table_from_dataframe(
                        session=session,
                        project_id=connector.project_id,
                        display_name=parsed.display_name,
                        df=df,
                        source_filename=parsed.source_filename,
                        connector_config_id=connector.id,
                        source_path=table_source_path,
                        # Syncs rewrite every tab on each run; an unchanged tab
                        # must not move its table's live transaction.
                        skip_unchanged=True,
                    )
                except Exception as exc:
                    logger.warning(
                        "StructuredTableHandler: create_table failed for %s: %s",
                        title,
                        exc,
                    )
                    # The session may be in an aborted-transaction state from
                    # the failed CREATE/INSERT.
                    session.rollback()
                    # Only the class name: driver messages can echo cell values
                    # into the admin UI's processing_error.
                    persisted_error = f"create_table: {type(exc).__name__}"
                    return HandlerResult(
                        status="failed",
                        file_id=file_asset_id,
                        error=persisted_error,
                    )

                created_row_total += dt.row_count
                source_locator = {
                    key: value
                    for key, value in {
                        "sheet_name": parsed.sheet_name,
                        "sheet_index": parsed.sheet_index,
                        "table_index": parsed.table_index,
                    }.items()
                    if value is not None
                }
                downstream_locator = {"table_index": parsed.table_index}
                record_edge(
                    session,
                    upstream_kind=AssetKind.FILE,
                    upstream_id=file_asset_id,
                    downstream_kind=AssetKind.DATATABLE,
                    downstream_id=dt.id,
                    edge_type="produces",
                    edge_metadata={
                        "kind": "structured_table_extraction",
                        "source_path": source_id,
                        "source_path_suffix": parsed.source_path_suffix,
                        "sheet_name": parsed.sheet_name,
                        "sheet_index": parsed.sheet_index,
                        "table_index": parsed.table_index,
                        "table_count": parsed.table_count,
                        "source_locator": {
                            "type": "workbook_sheet",
                            **source_locator,
                        },
                        "downstream_locator": {
                            "type": "datatable",
                            **downstream_locator,
                        },
                    },
                    locator=source_locator,
                    downstream_locator=downstream_locator,
                    tenant_id=file_asset.tenant_id,
                )
                session.commit()
                created_tables.append(
                    {
                        "id": str(dt.id),
                        "display_name": dt.display_name,
                        "source_path": table_source_path,
                        "source_filename": parsed.source_filename,
                        "sheet_name": parsed.sheet_name,
                        "sheet_index": parsed.sheet_index,
                        "table_index": parsed.table_index,
                        "table_count": parsed.table_count,
                        "row_count": dt.row_count,
                        "column_count": len(dt.columns),
                    }
                )

            from backend.core.tables.source_freshness import record_source_table_sync

            record_source_table_sync(
                file_asset,
                created_tables,
                content_hash=content_hash,
                modified_at=file_info.modified_at.isoformat(),
            )
            session.add(file_asset)
            session.commit()
            logger.info(
                "Structured tables created: file=%s tables=%d rows=%d",
                file_asset_id,
                len(created_tables),
                created_row_total,
            )
            return HandlerResult(
                status="processed" if created_tables else "skipped",
                file_id=file_asset_id,
                error=None if created_tables else "no materializable tables",
            )


class GenericFileAssetHandler(ContentHandler):
    """Stores non-extracted connector files as durable FileAssets.

    Connectors should preserve source bytes first. Format-specific parsing
    belongs in explicit downstream steps that can turn a FileAsset into
    Documents, DataTables, ontology objects, or other assets with their own
    provenance. This handler backs the historical ``register`` mode, but it
    now stores a real blob instead of a metadata-only placeholder.
    """

    # Single instance handles all four register-only categories.
    category: DataCategory = "other"
    mode: IngestMode = "register"

    async def handle(
        self,
        file_info: FileInfo,
        provider: StorageProvider,
        connector: ConnectorConfig,
        pipeline: Any,
        session_factory: Callable[[], Session],
        should_cancel: Callable[[], bool] | None = None,
        on_extraction_progress: Callable[[dict[str, Any]], None] | None = None,
    ) -> HandlerResult:
        from backend.config import settings

        # Stable provider ID for dedup, human name for display.
        source_id = file_info.path
        title = file_info.name or file_info.path

        from backend.core.ingestion.large_file_policy import missing_media_size_reason

        reason = file_info.size <= 0 and missing_media_size_reason(
            file_info.size, classify(file_info.mime_type, title), connector.connector_type
        )
        if reason:
            return HandlerResult(status="skipped", error=reason)

        if file_info.size > settings.max_upload_bytes:
            from backend.core.ingestion.large_connector_sync import handle_large_file

            return await handle_large_file(
                file_info=file_info,
                provider=provider,
                connector=connector,
                pipeline=pipeline,
                session_factory=session_factory,
                should_cancel=should_cancel,
                on_progress=on_extraction_progress,
            )

        try:
            data = await provider.read_file(file_info.path)
        except Exception as exc:
            logger.warning(
                "GenericFileAssetHandler: read_file failed for %s: %s",
                title,
                exc,
            )
            return HandlerResult(status="failed", error=f"read_file: {exc}")

        if len(data) > settings.max_upload_bytes:
            return HandlerResult(
                status="skipped",
                error=(f"file too large ({len(data)} bytes, limit {settings.max_upload_bytes})"),
            )

        extra_metadata = _connector_file_metadata(file_info)
        data_category = classify(file_info.mime_type, title)
        content_hash = compute_hash(data)

        with session_factory() as session:
            file_asset = upsert_connector_file(
                session,
                project_id=connector.project_id,
                tenant_id=connector.tenant_id,
                connector_id=connector.id,
                source_path=source_id,
                data=data,
                filename=title,
                content_type=file_info.mime_type or "application/octet-stream",
                name=title,
                object_storage=getattr(pipeline, "object_storage", None),
                metadata={
                    **extra_metadata,
                    "source": "connector_file_asset",
                    "source_path": source_id,
                    "data_category": data_category,
                    "content_hash": content_hash,
                    "provider_content_hash": file_info.content_hash,
                    "connector_config_id": str(connector.id),
                    "registered_without_download": False,
                    "stored_as_generic_file": True,
                },
            )
            emit_connector_output_lineage(
                session,
                connector_config_id=connector.id,
                project_id=connector.project_id,
                downstream_kind=AssetKind.FILE,
                downstream_id=file_asset.id,
                source_path=source_id,
                source_filename=title,
            )
            session.commit()
            return HandlerResult(status="processed", file_id=file_asset.id)


# Registry: (category, mode) -> handler instance.
# `mode == "off"` is intentionally absent — the worker short-circuits before
# looking up the handler when the configured mode is off.
_generic_file_handler = GenericFileAssetHandler()
HANDLERS: dict[tuple[DataCategory, IngestMode], ContentHandler] = {
    ("documents", "extract"): DocumentTextHandler(),
    ("spreadsheets", "tables"): StructuredTableHandler(),
    ("images", "register"): _generic_file_handler,
    ("audio", "register"): _generic_file_handler,
    ("video", "register"): _generic_file_handler,
    ("other", "register"): _generic_file_handler,
}
