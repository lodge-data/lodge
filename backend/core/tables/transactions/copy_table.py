"""Stream a selected table into fresh storage and publish its head once."""

from __future__ import annotations

import hashlib
import tempfile
import uuid
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TYPE_CHECKING, Any

from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.auth.project_access import verify_project_access
from backend.core.policies.project_policy import ProjectPolicyOperation, enforce_project_policy
from backend.core.tables.access.destination_rows import (
    TableDestinationUnavailable,
    prepare_destination_rows,
    selection_head,
)
from backend.core.tables.access.files import FILE_ACCESS_KEY, summarize_tuple_column
from backend.core.tables.access.governor import CompleteCopyRefused, ReadGovernor
from backend.core.tables.access.row_provenance import ROW_PROVENANCE_COLUMN
from backend.core.tables.access.selected_stream import open_governed_table_selection
from backend.core.tables.ingestion.branching import (
    branch_for_table_write,
    record_table_change,
    visible_table_or_none,
)
from backend.core.tables.ingestion.column_schema import (
    INTERNAL_ACCESS_TUPLE_COLUMN,
    INTERNAL_ROW_ID_COLUMN,
    is_internal_column,
)
from backend.core.tables.ingestion.core import resolve_new_table_storage_format
from backend.core.tables.ingestion.physical_names import allocate_data_table_name
from backend.core.tables.storage.parquet import put_parquet_file
from backend.core.tables.transactions.copy_publication import publish_table_copy
from backend.models.tables.data_tables import STORAGE_FORMAT_NATIVE, DataTable
from backend.models.tables.files import CONTENT_DATA, DataTableFile
from backend.modules.object_storage.transaction_allocations import ObjectAllocation
from backend.modules.object_storage.transaction_writes import track_transaction_writes

if TYPE_CHECKING:
    import pyarrow as pa


def copy_selected_table(
    session: Session,
    source: DataTable,
    user: AuthUser,
    *,
    display_name: str,
    columns: Sequence[str] | None = None,
    progress: Callable[[int], None] | None = None,
    complete: bool = False,
) -> tuple[DataTable, frozenset[uuid.UUID]]:
    """Caller owns commit/cancel; rollback removes only this copy's new objects.

    ``complete`` copies every column and row, refusing with
    ``CompleteCopyRefused`` when the viewer cannot read all of them.
    """
    import pyarrow as pa
    import pyarrow.parquet as pq

    admitted = visible_table_or_none(session, source.id)
    if admitted is None:
        raise PermissionError("Copy source is unavailable in this branch")
    source = admitted
    verify_project_access(session, source.project_id, user, capability="asset.write.content")
    enforce_project_policy(
        session,
        project_id=source.project_id,
        actor=user,
        operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
    )
    branch = branch_for_table_write(session, project_id=source.project_id)
    governor = ReadGovernor.for_table(session, source)
    selected = (
        list(columns)
        if columns is not None
        else governor.visible_columns(
            [
                str(column["name"])
                for column in source.columns
                if not is_internal_column(str(column["name"]))
            ]
        )
    )
    schema_before = source.columns
    head = selection_head(session, source, selected, operation="export")
    session.refresh(source)
    if columns is None and source.columns != schema_before:
        raise TableDestinationUnavailable("Table schema changed during copy admission; retry.")
    if complete and columns is not None:
        raise ValueError("A complete copy selects every column")
    if complete and len(selected) != sum(
        not is_internal_column(str(column["name"])) for column in source.columns
    ):
        raise CompleteCopyRefused("a complete copy needs access to every column")
    declared = {str(column["name"]): column for column in source.columns}
    storage_format = resolve_new_table_storage_format()
    with open_governed_table_selection(
        session,
        source,
        user,
        columns=None if complete else selected,
        operation="export",
        complete=complete,
    ) as stream:
        internal = (
            [INTERNAL_ROW_ID_COLUMN]
            if INTERNAL_ROW_ID_COLUMN in stream.physical_schema.names
            else []
        )
        schema = pa.schema(
            [stream.physical_schema.field(name) for name in [*selected, *internal]]
            + [
                pa.field(ROW_PROVENANCE_COLUMN, pa.string()),
                pa.field(INTERNAL_ACCESS_TUPLE_COLUMN, pa.string()),
            ]
        )
        destination = DataTable(
            tenant_id=source.tenant_id,
            project_id=source.project_id,
            project_branch_id=branch.id if branch else None,
            display_name=display_name,
            pg_table_name=allocate_data_table_name(session, source.project_id, display_name),
            columns=[declared[name] for name in selected]
            + [
                {"name": name, "type": "TEXT"}
                for name in [*internal, ROW_PROVENANCE_COLUMN, INTERNAL_ACCESS_TUPLE_COLUMN]
            ],
            row_count=0,
            storage_format=storage_format,
            producer_kind="library",
        )
        session.add(destination)
        session.flush()
        allocation = ObjectAllocation(session, source.project_id, destination.id)
        transaction_id = uuid.uuid4()
        files: list[DataTableFile] = []
        artifacts: list[dict[str, Any]] = []
        row_count = 0
        retained: set[uuid.UUID] = {uuid.UUID(value) for value in head["operation_floors"]["read"]}
        if storage_format != STORAGE_FORMAT_NATIVE:
            from backend.core.tables.transactions.copy_table_iceberg import FreshIcebergCopy

            iceberg = FreshIcebergCopy(
                session, source, destination, user, schema, head, selected, allocation
            )
        else:
            iceberg = None

        def stage(values: pa.Table) -> None:
            nonlocal row_count
            if progress is not None:
                progress(row_count)
            with tempfile.TemporaryDirectory(prefix="lodge-table-copy-") as temporary:
                path = Path(temporary) / "batch.parquet"
                pq.write_table(values, path, compression="zstd")
                with path.open("rb") as handle:
                    digest = hashlib.file_digest(handle, "sha256").hexdigest()
                if iceberg is not None:
                    key, size = iceberg.put(path)
                else:
                    prefix = f"datatables/{source.project_id}/{destination.id}/transactions"
                    key = f"{prefix}/{transaction_id}_{uuid.uuid4()}.parquet"
                    track_transaction_writes(session, [key], allocation=allocation)
                    size = put_parquet_file(path, key)
                    access = summarize_tuple_column(values)
                    if access is None:
                        raise RuntimeError("Copied row access summary is missing")
                    files.append(
                        DataTableFile(
                            tenant_id=destination.tenant_id,
                            project_branch_id=destination.project_branch_id,
                            datatable_id=destination.id,
                            content=CONTENT_DATA,
                            parquet_object_key=key,
                            row_count=values.num_rows,
                            size_bytes=size,
                            begin_transaction_id=transaction_id,
                            file_order=len(files),
                            row_id_start=row_count,
                            metadata_json={
                                "copy_sha256": digest,
                                FILE_ACCESS_KEY: access.as_metadata(),
                            },
                        )
                    )
                artifacts.append({"key": key, "size": size, "sha256": digest})
            row_count += values.num_rows

        for batch in stream:
            rows = prepare_destination_rows(
                session,
                source,
                destination,
                user,
                batch.source_rows.to_pylist(),
                selected,
                selection=head,
            )
            stage(pa.Table.from_pylist(rows, schema=schema))
            retained.update(batch.tuple_ids)
        # Empty copies retain metadata floors and their exact physical types.
        if not artifacts:
            prepare_destination_rows(
                session, source, destination, user, [], selected, selection=head
            )
            stage(pa.Table.from_batches([], schema=schema))
        if progress is not None:
            progress(row_count)
        snapshot = iceberg.finish(artifacts) if iceberg is not None else None
        if iceberg is not None:
            artifacts = iceberg.artifact_manifest(artifacts)
        publish_table_copy(
            session,
            source,
            destination,
            user,
            selection=head,
            columns=selected,
            transaction_id=transaction_id,
            files=files,
            artifacts=artifacts,
            row_count=row_count,
            parquet_key=iceberg.reference if iceberg is not None else files[0].parquet_object_key,
            iceberg_snapshot_id=snapshot,
            allocation_id=allocation.id,
        )
        record_table_change(session, branch=branch, table=destination, change_type="created")
        return destination, frozenset(retained)
