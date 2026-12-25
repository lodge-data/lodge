"""Structured data (CSV/Excel) table endpoint facade."""

from __future__ import annotations

from fastapi import APIRouter

from backend.api.tables.basic import delete_table, get_table, list_tables
from backend.api.tables.basic import router as basic_router
from backend.api.tables.cleanup_jobs import router as cleanup_router
from backend.api.tables.derivation import router as derivation_router
from backend.api.tables.live_source import router as live_source_router
from backend.api.tables.preview import (
    ColumnStatisticsResponse,
    get_column_statistics,
    list_table_transactions,
    preview_table,
    preview_table_transaction,
)
from backend.api.tables.preview import router as preview_router
from backend.api.tables.row_origin import router as row_origin_router
from backend.api.tables.schema import (
    _ExpectedSchemaBody,
    _SchemaOverride,
    _SchemaOverridesBody,
    get_schema_drift,
    get_schema_history,
    patch_table_schema_overrides,
    set_expected_schema,
)
from backend.api.tables.schema import router as schema_router
from backend.api.tables.schemas import ALLOWED_EXTENSIONS, TableUploadJobResponse
from backend.api.tables.upload import router as upload_router
from backend.api.tables.upload import upload_table
from backend.api.tables.versions import (
    SnapshotRequest,
    count_table_versions,
    create_table_version,
    diff_table_versions,
    list_table_versions,
    read_table_version,
    restore_table_version,
)
from backend.api.tables.versions import router as version_router

router = APIRouter()
for route in (
    upload_router,
    cleanup_router,
    basic_router,
    live_source_router,
    preview_router,
    row_origin_router,
    schema_router,
    version_router,
    derivation_router,
):
    router.include_router(route, prefix="/tables", tags=["tables"])

__all__ = [
    "ALLOWED_EXTENSIONS",
    "ColumnStatisticsResponse",
    "SnapshotRequest",
    "TableUploadJobResponse",
    "_ExpectedSchemaBody",
    "_SchemaOverride",
    "_SchemaOverridesBody",
    "count_table_versions",
    "create_table_version",
    "delete_table",
    "diff_table_versions",
    "get_column_statistics",
    "get_schema_drift",
    "get_schema_history",
    "get_table",
    "list_table_transactions",
    "list_table_versions",
    "list_tables",
    "patch_table_schema_overrides",
    "preview_table",
    "preview_table_transaction",
    "read_table_version",
    "restore_table_version",
    "router",
    "set_expected_schema",
    "upload_table",
]
