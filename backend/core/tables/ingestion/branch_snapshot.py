"""One atomic, independent physical snapshot for a logical table branch fork."""

from __future__ import annotations

import hashlib
import tempfile
import uuid
from pathlib import Path
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_fingerprint import fork_point_details
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.access.branch_copies import (
    begin_branch_copy,
    finish_branch_copy,
    publish_branch_copy,
)
from backend.core.tables.access.files import FILE_ACCESS_KEY, summarize_tuple_column
from backend.core.tables.access.governor import CompleteCopyRefused, ReadGovernor
from backend.core.tables.duckdb import read_datatable_arrow
from backend.core.tables.ingestion.column_schema import is_internal_column
from backend.core.tables.ingestion.physical_names import allocate_data_table_name
from backend.core.tables.storage.parquet import put_parquet_file
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.core.tables.transactions.common import (
    _assert_datatable_write_scope,
    _build_transaction_key,
    _publish_live_datatable_materialized,
)
from backend.core.tables.transactions.copy_table_iceberg import FreshIcebergCopy
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import DataTableFile
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.object_storage.transaction_allocations import ObjectAllocation
from backend.modules.object_storage.transaction_writes import track_transaction_writes
from backend.modules.project_branches.branches import record_branch_change

_COPIED_METADATA = (
    "columns",
    "source_filename",
    "connector_config_id",
    "source_path",
    "document_id",
    "content_hash",
    "expected_schema",
    "schema_overrides",
    "pk_columns",
    "producer_kind",
    "producer_ref",
)


def create_branch_snapshot(session: Session, branch: Any, source: DataTable) -> DataTable:
    """Caller owns commit; source floors, copied bytes and certificates move together."""
    import pyarrow.parquet as pq

    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:p,1963))"),
        {"p": str(source.project_id)},
    )
    working = DataTable(
        tenant_id=source.tenant_id,
        project_id=source.project_id,
        project_branch_id=branch.id,
        display_name=source.display_name,
        storage_format=source.storage_format,
        row_count=0,
        pg_table_name=allocate_data_table_name(
            session, source.project_id, f"{source.display_name}_{branch.id.hex[:12]}"
        ),
        **{name: getattr(source, name) for name in _COPIED_METADATA},
    )
    session.add(working)
    session.flush()

    def record():
        record_branch_change(
            session,
            project_id=source.project_id,
            tenant_id=source.tenant_id,
            resource_kind="datatable",
            resource_id=working.id,
            logical_resource_id=source.id,
            display_name=working.display_name,
            change_type="updated",
            details={
                **fork_point_details(source),
                "row_count": source.row_count,
                "columns": [column["name"] for column in source.columns],
            },
        )

    # Establish the canonical logical family before pinning its source manifest.
    record()
    with selected_branch_scope(None):
        pinned = begin_branch_copy(session, source, working)
        arrow = read_datatable_arrow(
            session,
            source,
            governor=ReadGovernor.for_complete_copy(session, source, inspect_rows=True),
        )
    if {name for name in arrow.column_names if not is_internal_column(name)} != {
        column["name"] for column in source.columns if not is_internal_column(column["name"])
    }:
        raise CompleteCopyRefused("source schema differs from its complete physical snapshot")
    _assert_datatable_write_scope(working)
    allocation = ObjectAllocation(session, source.project_id, working.id)
    artifacts: dict[str, dict[str, Any]] = {}
    warehouse = (
        FreshIcebergCopy.for_branch(session, source, working, arrow.schema, pinned, allocation)
        if working.storage_format == "iceberg"
        else None
    )
    head = uuid.uuid4()
    files = []
    with tempfile.TemporaryDirectory(prefix="lodge-branch-copy-") as temporary:
        path = Path(temporary) / "rows.parquet"
        pq.write_table(arrow, path)
        if warehouse is None:
            key = _build_transaction_key(source.project_id, working.id, head)
            with datatable_storage_scope(working.tenant_id):
                track_transaction_writes(session, [key], allocation=allocation)
                size = put_parquet_file(path, key)
        else:
            key, size = warehouse.put(path)
        with path.open("rb") as handle:
            digest = hashlib.file_digest(handle, "sha256").hexdigest()
        artifacts[key] = {"key": key, "size": size, "sha256": digest}
    if warehouse is None:
        access = summarize_tuple_column(arrow)
        files.append(
            DataTableFile(
                tenant_id=working.tenant_id,
                project_branch_id=working.project_branch_id,
                datatable_id=working.id,
                content="data",
                parquet_object_key=key,
                row_count=arrow.num_rows,
                size_bytes=size,
                begin_transaction_id=head,
                file_order=0,
                row_id_start=0,
                metadata_json={
                    "copy_sha256": digest,
                    **({FILE_ACCESS_KEY: access.as_metadata()} if access is not None else {}),
                },
            )
        )
        snapshot = None
    else:
        snapshot = warehouse.finish(list(artifacts.values()))
        artifacts = {
            item["key"]: item for item in warehouse.artifact_manifest(list(artifacts.values()))
        }
    publish_branch_copy(
        session,
        source,
        working,
        pinned,
        allocation,
        head=head,
        files=files,
        artifacts=list(artifacts.values()),
        parquet_key=warehouse.reference if warehouse is not None else key,
        snapshot=snapshot,
    )
    transaction = session.get(DataTableTransaction, head)
    if transaction is None:
        raise RuntimeError("Branch snapshot was not published")
    _publish_live_datatable_materialized(
        session,
        datatable=working,
        transaction=transaction,
        row_count=arrow.num_rows,
        columns_count=len(source.columns),
    )
    copied = read_datatable_arrow(
        session,
        working,
        governor=ReadGovernor.for_complete_copy(session, working, inspect_rows=True),
    )
    finish_branch_copy(
        session, source, working, pinned, arrow, copied, allocation, list(artifacts.values())
    )
    record()
    session.flush()
    return working
