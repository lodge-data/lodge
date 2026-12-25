"""Output materialization helpers for Python transforms."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.core.db.owner_operations import create_asset_table, drop_asset_table
from backend.core.security.sql_safety import (
    PG_IDENT_RE,
    is_valid_data_table_name,
    quote_ident,
)
from backend.core.tables.ingestion.branching import branch_scoped_physical_name
from backend.core.tables.ingestion.core import (
    _detect_pg_type,
    resolve_new_table_storage_format,
    sanitize_and_deduplicate_columns,
    with_row_ids,
)
from backend.core.tables.ingestion.physical_names import allocate_data_table_name
from backend.core.tables.transactions import commit_snapshot
from backend.core.transforms.execution.sql import TransformExecutionError
from backend.core.transforms.output_table import existing_output_for_rewrite
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform


def materialize_python_output(
    session: Session,
    transform: Transform,
    df: Any,
    *,
    snapshots: dict[str, tuple[uuid.UUID, uuid.UUID | None]],
    downstream_policy: str | None = None,
    materialization_context: dict[str, Any] | None = None,
    error_cls: type[TransformExecutionError],
    bad_output_name_message: str,
    output_col_message: str,
) -> tuple[uuid.UUID, str, int, list[dict[str, Any]], list[Any]]:
    """Persist the output DataFrame as a new or replaced DataTable, with its row sources."""
    from backend.core.transforms.lineage import split_output_lineage_sidecar
    from backend.core.transforms.lineage.input_snapshots import (
        bind_input_lineage,
        snapshots_by_table,
    )
    from backend.core.transforms.lineage.python_column_sources import split_column_sources
    from backend.core.transforms.lineage.row_sources import (
        python_row_sources,
        with_row_sources,
        without_row_provenance,
    )

    df, column_sources = split_column_sources(session, df, snapshots)
    # Row sources are read, and passed-through provenance dropped, before column
    # names are sanitized: sanitizing turns ``__lodge_row_sources`` into a plain
    # ``lodge_row_sources`` user column. ``snapshots`` are the inputs this run
    # staged, so a row can only name rows of what it actually read.
    row_sources = python_row_sources(df, snapshots)
    df = without_row_provenance(df)
    if len(df.columns) > 0:
        df.columns = sanitize_and_deduplicate_columns([str(c) for c in df.columns])
    df, granular_lineage = split_output_lineage_sidecar(df, transform_id=transform.id)
    if granular_lineage:
        granular_lineage = bind_input_lineage(granular_lineage, snapshots_by_table(snapshots))
    # Every row gets an id, as an ingested table's do, so a transform that
    # reads this output can name the rows it was built from.
    df = with_row_sources(with_row_ids(df), row_sources)

    columns_meta: list[dict[str, Any]] = []
    col_defs: list[tuple[str, str]] = []
    for col_name in df.columns:
        col_str = str(col_name)
        if not PG_IDENT_RE.fullmatch(col_str):
            raise error_cls(output_col_message)
        pg_type = _detect_pg_type(df[col_name])
        columns_meta.append({"name": col_str, "type": pg_type})
        if col_str in column_sources:
            columns_meta[-1]["source_columns"] = column_sources[col_str]
        col_defs.append((col_str, pg_type))

    # A table hidden by an access refresh raises here: creating a fresh one
    # would leave the transform with two outputs.
    existing_dt = existing_output_for_rewrite(session, transform)

    output_pg = allocate_data_table_name(
        session,
        transform.project_id,
        branch_scoped_physical_name(transform.display_name),
        owner=existing_dt,
    )
    if not is_valid_data_table_name(output_pg):
        raise error_cls(bad_output_name_message)
    quoted_output = quote_ident(output_pg)

    # Only this transform's own previous output relation is ever dropped.
    # The allocated name is free of every other table, so CREATE below fails
    # rather than replaces if another writer took it in the meantime.
    if existing_dt is not None and is_valid_data_table_name(existing_dt.pg_table_name):
        drop_asset_table(session, existing_dt.pg_table_name)

    if not col_defs:
        col_defs = [("_empty", "TEXT")]
        columns_meta.append({"name": "_empty", "type": "TEXT"})
    create_asset_table(session, output_pg, col_defs)

    if len(df) > 0 and len(df.columns) > 0:
        connection = session.connection()
        df.to_sql(
            output_pg,
            connection,
            if_exists="append",
            index=False,
            method="multi",
            chunksize=1000,
        )

    row_count = int(session.execute(text(f"SELECT COUNT(*) FROM {quoted_output}")).scalar_one())

    if existing_dt is not None:
        existing_dt.pg_table_name = output_pg
        existing_dt.columns = columns_meta
        existing_dt.row_count = row_count
        existing_dt.tenant_id = transform.tenant_id
        existing_dt.display_name = transform.display_name
        datatable = existing_dt
    else:
        datatable = DataTable(
            id=uuid.uuid4(),
            project_id=transform.project_id,
            tenant_id=transform.tenant_id,
            display_name=transform.display_name,
            pg_table_name=output_pg,
            columns=columns_meta,
            row_count=row_count,
            source_filename=f"transform:{transform.id}",
            storage_format=resolve_new_table_storage_format(),
        )
        session.add(datatable)

    session.flush()
    commit_snapshot(
        session,
        datatable_id=datatable.id,
        df=df,
        schema_snapshot=columns_meta,
        idempotency_key=f"python-transform:{transform.id}:tx:{uuid.uuid4()}",
        message=f"python transform {transform.id}",
        downstream_policy=downstream_policy,
        materialization_context=materialization_context,
        # A rerun that produces the same rows keeps the output's head, unless
        # cell lineage is keyed by this run's fresh row ids.
        skip_unchanged=not granular_lineage,
    )
    session.refresh(datatable)
    return datatable.id, output_pg, row_count, columns_meta, granular_lineage


__all__ = ["materialize_python_output"]
