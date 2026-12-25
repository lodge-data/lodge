"""Identity types from the immutable snapshot that produced a target mapping."""

from __future__ import annotations

import tempfile
import uuid
from collections.abc import Callable
from pathlib import Path

import pyarrow as pa
from sqlmodel import Session

from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.duckdb.arrow_schema import (
    _merge_declared_and_footer_schema,
    _schema_from_datatable,
)
from backend.core.tables.storage.tenant import datatable_storage_scope
from backend.core.tables.transactions.change_rows import ChangeRows
from backend.core.tables.transactions.changes import _source_schema
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.ontology.tabular_mapping.target_run_history import (
    completed_target_snapshot_run,
)


def target_snapshot_schema(
    session: Session,
    table: DataTable,
    mapping: TabularOntologyMapping,
    *,
    check: Callable[[], None],
    current_source: bool = False,
    source_transaction_id: uuid.UUID | None = None,
) -> pa.Schema | None:
    """Use the same first-file schema merge as the materialization Arrow reader.

    Reading the footer decodes no source rows. A join source follows its live
    transaction; an entity target follows its latest materialization input.
    Tables with no transaction retain their legacy metadata-only behavior.
    """
    check()
    transaction_id = source_transaction_id or table.live_transaction_id
    if not current_source:
        completed = completed_target_snapshot_run(session, mapping)
        if completed is not None:
            transaction_id = completed.source_transaction_id
    if transaction_id is None:
        return None
    transaction = session.get(DataTableTransaction, transaction_id)
    if transaction is None or (
        transaction.datatable_id,
        transaction.tenant_id,
        transaction.project_branch_id,
    ) != (table.id, table.tenant_id, table.project_branch_id):
        raise ValueError("relationship target snapshot is missing or outside table scope")
    pinned_table = (
        table
        if current_source
        else table.model_copy(update={"columns": transaction.schema_snapshot})
    )
    if transaction.iceberg_snapshot_id is not None:
        from backend.core.tables.iceberg.reader import iceberg_arrow_batch_reader

        governor = ReadGovernor.for_snapshot(session, table, transaction_id)
        declared = _schema_from_datatable(pinned_table)
        if any(name.casefold() in governor.hidden_columns for name in declared.names):
            raise PermissionError("relationship target schema contains restricted columns")
        with iceberg_arrow_batch_reader(
            project_id=table.project_id,
            datatable_id=table.id,
            tenant_id=table.tenant_id,
            snapshot_id=transaction.iceberg_snapshot_id,
            row_cap=0,
            governor=governor,
        ) as reader:
            check()
            return _merge_declared_and_footer_schema(declared, reader.schema)
    with tempfile.TemporaryDirectory(prefix="lodge-target-schema-") as directory:
        rows = ChangeRows(Path(directory), None, 1, check, 2 * 1024 * 1024 * 1024)
        try:
            with datatable_storage_scope(table.tenant_id):
                schema = _source_schema(session, pinned_table, transaction, rows)
                check()
                return schema
        finally:
            rows.close()


def arrow_identity_types(schema: pa.Schema) -> dict[str, str]:
    """Describe the scalar representation returned by Arrow's Python decoder."""
    result = {}
    for field in schema:
        kind = field.type
        if pa.types.is_integer(kind):
            result[field.name] = "HUGEINT"  # includes unsigned 64-bit Arrow values
        elif pa.types.is_floating(kind):
            result[field.name] = "FLOAT4" if kind.bit_width == 32 else "DOUBLE"
        elif pa.types.is_decimal(kind):
            result[field.name] = f"DECIMAL({kind.precision},{kind.scale})"
        elif pa.types.is_boolean(kind):
            result[field.name] = "BOOLEAN"
        elif pa.types.is_string(kind) or pa.types.is_large_string(kind):
            result[field.name] = "TEXT"
        else:
            result[field.name] = ""
    return result
