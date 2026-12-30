"""SQL transform materialization paths."""

from __future__ import annotations

import logging
import uuid
from typing import TYPE_CHECKING, Any

from sqlalchemy import text as _text
from sqlmodel import Session

from backend.core.db.owner_operations import create_asset_table_as, drop_asset_table
from backend.core.security.sql_safety import is_valid_data_table_name, quote_ident
from backend.core.transforms.errors import TransformExecutionError, TransformResult
from backend.core.transforms.incremental import IncrementalInputs
from backend.core.transforms.sql.validation import (
    _MSG_BAD_OUTPUT_NAME,
    _MSG_EXEC_FAILED,
    _postgres_failure_message,
)
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform

if TYPE_CHECKING:
    import pandas as pd

    from backend.core.transforms.input_resolution import ResolvedInputAsset
    from backend.core.transforms.lineage.types import OutputCellLineage

logger = logging.getLogger(__name__)


def _sql_output_frame(
    arrow_result: Any, *, transform_id: uuid.UUID
) -> tuple[pd.DataFrame, list[OutputCellLineage]]:
    """Shape a DuckDB result into the frame a SQL transform writes.

    Returns ``(frame, granular_lineage)``. Debug previews use the same frame
    so a preview shows exactly the columns a real run materializes.
    """
    from backend.core.tables.ingestion.core import sanitize_and_deduplicate_columns
    from backend.core.transforms.lineage import split_output_lineage_sidecar

    df = arrow_result.to_pandas()
    # Match the legacy CREATE TABLE AS behaviour: reject duplicate
    # column names instead of silently renaming. The legacy path
    # would have errored at Postgres ("column 'foo' specified
    # more than once"); silent dedup would let a SQL like
    # ``SELECT a, a FROM t`` succeed on DuckDB and produce a row
    # set the user didn't ask for. Sanitizer still runs after the
    # check to handle column names with whitespace / non-ident
    # chars, which Postgres also accepts via quoting and we need
    # to canonicalise for the projection.
    raw_cols = list(df.columns)
    if len(raw_cols) != len(set(raw_cols)):
        seen: set[str] = set()
        dupes = sorted({c for c in raw_cols if c in seen or seen.add(c)})  # type: ignore[func-returns-value]
        raise TransformExecutionError(
            f"SQL transform output has duplicate column names: {dupes}. "
            "Alias them in the SELECT to make each name unique."
        )
    df.columns = sanitize_and_deduplicate_columns(df.columns.tolist())
    return split_output_lineage_sidecar(df, transform_id=transform_id)


def _materialize_duckdb_arrow_result(
    session: Session,
    transform: Transform,
    arrow_result: Any,
    *,
    downstream_policy: str | None,
    resolved_input_assets: list[ResolvedInputAsset] | None,
    materialization_context: dict[str, Any] | None,
    log_label: str,
    input_transaction_ids: dict[uuid.UUID, uuid.UUID | None],
    incremental: IncrementalInputs | None = None,
    row_sources: list[str] | None = None,
    column_sources: dict[str, list[dict[str, str]]] | None = None,
) -> TransformResult:
    """Write a DuckDB result as the transform's output table.

    ``row_sources`` is one ``__lodge_row_sources`` value per result row (see
    ``row_trace``); without it the output records no row sources.
    """
    from backend.core.tables.ingestion.core import create_table_from_dataframe
    from backend.core.transforms.lineage import finalize_transform_run
    from backend.core.transforms.lineage.input_snapshots import bind_input_lineage
    from backend.core.transforms.lineage.row_sources import with_row_sources
    from backend.core.transforms.output_table import existing_output_table
    from backend.core.transforms.sql.column_sources import (
        append_column_dependencies,
        record_column_dependencies,
    )

    df, granular_lineage = _sql_output_frame(arrow_result, transform_id=transform.id)
    del arrow_result
    granular_lineage = bind_input_lineage(granular_lineage, input_transaction_ids)
    if row_sources is not None:
        df = with_row_sources(df, row_sources)

    appended_rows: int | None = None
    try:
        existing = _incremental_output(session, transform) if incremental is not None else None
        if existing is not None and incremental is not None:
            if not df.empty:
                append_column_dependencies(existing, column_sources)
            appended_rows = _append_incremental_output(
                session, existing, df, incremental, materialization_context
            )
            dt = existing
        else:
            # Raises while an access refresh hides the output: it is not gone,
            # and writing it as missing would fail the run.
            existing_output_table(session, transform)
            dt = create_table_from_dataframe(
                session=session,
                project_id=transform.project_id,
                display_name=transform.display_name,
                df=df,
                source_filename=f"transform:{transform.id}",
                target_datatable_id=transform.output_asset_id,
                downstream_policy=downstream_policy,
                materialization_context=materialization_context,
                # finalize_transform_run emits this output's materialization
                # with the transform's own metadata; emitting here as well
                # would put two events on the stream for one write.
                emit_materialization=False,
                # Keep the snapshot and its lineage in the caller's transaction.
                # Access holds allow the writer to finish before commit.
                transactional=True,
                # A rerun that produces the same rows keeps the output's head,
                # unless cell lineage is keyed by this run's fresh row ids.
                skip_unchanged=not granular_lineage,
                before_snapshot=lambda _session, table: record_column_dependencies(
                    table, column_sources
                ),
            )
    except TransformExecutionError:
        raise
    except Exception as exc:
        logger.exception("SQL transform materialization failed: transform=%s", transform.id)
        raise TransformExecutionError(_MSG_EXEC_FAILED) from exc

    dt.tenant_id = transform.tenant_id
    session.add(dt)
    columns_meta = list(dt.columns or [])
    row_count = appended_rows if appended_rows is not None else int(dt.row_count or 0)
    output_id = dt.id

    finalize_transform_run(
        session,
        transform,
        output_asset_kind="datatable",
        output_asset_id=output_id,
        row_count=row_count,
        granular_lineage=granular_lineage,
        output_transaction_id=dt.live_transaction_id,
        downstream_policy=downstream_policy,
        resolved_input_assets=resolved_input_assets,
        materialization_context=materialization_context,
    )

    logger.info(
        "%s: id=%s output=%s rows=%d",
        log_label,
        transform.id,
        dt.pg_table_name,
        row_count,
    )
    return TransformResult(
        output_datatable_id=output_id,
        pg_table_name=dt.pg_table_name,
        row_count=row_count,
        columns=columns_meta,
    )


def _incremental_output(session: Session, transform: Transform) -> DataTable | None:
    """The output table an incremental run appends to, once a first run created it.

    A table hidden by an access refresh reads as None here; the full rewrite it
    then falls back to checks for that and waits.
    """

    if transform.output_asset_id is None:
        return None
    table = session.get(DataTable, transform.output_asset_id)
    if (
        table is None
        or table.archived_at is not None
        or table.project_id != transform.project_id
        or table.live_transaction_id is None
    ):
        return None
    return table


def _append_incremental_output(
    session: Session,
    table: DataTable,
    df: Any,
    incremental: IncrementalInputs,
    materialization_context: dict[str, Any] | None,
) -> int:
    """Append one window's result. Its columns must match the output table's."""

    from backend.core.tables.ingestion.column_schema import (
        INTERNAL_ROW_SOURCES_COLUMN,
        is_internal_column,
    )
    from backend.core.tables.transactions import commit_append

    stored = [str(column["name"]) for column in table.columns or [] if column.get("name")]
    declared = [name for name in stored if not is_internal_column(name)]
    produced = [str(column) for column in df.columns if column != INTERNAL_ROW_SOURCES_COLUMN]
    if set(produced) != set(declared):
        raise TransformExecutionError(
            "The transform's columns changed since its output table was created "
            f"(now {sorted(produced)}, table has {sorted(declared)}). Clear the output "
            "table's cursor to rebuild it, or keep the column list stable."
        )
    if df.empty:
        return 0
    from backend.core.middleware.tenant_context import tenant_scope

    # The append belongs to the output table's tenant whatever scope the caller
    # runs in; a transaction stamped otherwise is invisible to the table's readers.
    with tenant_scope(table.tenant_id):
        commit_append(
            session,
            datatable_id=table.id,
            # Each window's rows keep their sources when the table records them.
            df=df[[*declared, *_row_sources_column(stored, df)]],
            schema_snapshot=list(table.columns or []),
            idempotency_key=incremental.idempotency_key,
            message=f"{table.display_name}: {len(df)} rows",
            materialization_context=materialization_context,
        )
    session.refresh(table)
    return int(len(df))


def _row_sources_column(stored: list[str], df: Any) -> list[str]:
    from backend.core.tables.ingestion.column_schema import INTERNAL_ROW_SOURCES_COLUMN

    column = INTERNAL_ROW_SOURCES_COLUMN
    return [column] if column in stored and column in df.columns else []


def _execute_via_postgres_legacy(
    session: Session,
    transform: Transform,
    select_sql: str,
    *,
    downstream_policy: str | None = None,
    resolved_input_assets: list[ResolvedInputAsset] | None = None,
    materialization_context: dict[str, Any] | None = None,
) -> TransformResult:
    """Legacy path: at least one input has no live transaction
    (Postgres-only DataTable). Falls back to the original
    DROP+CREATE TABLE AS dance against the per-asset Postgres
    projection. Goes away once the projection is retired."""
    import pandas as pd

    from backend.core.tables.ingestion.branching import branch_scoped_physical_name
    from backend.core.tables.ingestion.core import resolve_new_table_storage_format
    from backend.core.tables.ingestion.physical_names import allocate_data_table_name
    from backend.core.tables.transactions import commit_snapshot
    from backend.core.transforms.output_table import existing_output_for_rewrite

    existing_dt = existing_output_for_rewrite(session, transform)

    output_pg = allocate_data_table_name(
        session,
        transform.project_id,
        branch_scoped_physical_name(transform.display_name),
        owner=existing_dt,
    )
    if not is_valid_data_table_name(output_pg):
        raise TransformExecutionError(_MSG_BAD_OUTPUT_NAME)
    quoted_output = quote_ident(output_pg)

    # Only this transform's own previous output relation is ever dropped.
    # The allocated name is free of every other table, so CREATE below fails
    # rather than replaces if another writer took it in the meantime.
    if existing_dt is not None and is_valid_data_table_name(existing_dt.pg_table_name):
        try:
            drop_asset_table(session, existing_dt.pg_table_name)
        except Exception as exc:  # noqa: BLE001
            logger.exception(
                "Failed dropping previous output table for transform %s: %s",
                transform.id,
                existing_dt.pg_table_name,
            )
            raise TransformExecutionError(_MSG_EXEC_FAILED) from exc

    try:
        create_asset_table_as(session, output_pg, select_sql)
        rows = session.execute(
            _text(
                "SELECT column_name, data_type FROM information_schema.columns "
                "WHERE table_schema = 'public' AND table_name = :name "
                "ORDER BY ordinal_position"
            ),
            {"name": output_pg},
        ).all()
        columns_meta = [{"name": r[0], "type": r[1]} for r in rows]
        row_count = int(
            session.execute(_text(f"SELECT COUNT(*) FROM {quoted_output}")).scalar_one()
        )
        output_df = pd.read_sql_query(
            _text(f"SELECT * FROM {quoted_output}"),
            session.connection(),
        )
    except Exception as exc:
        logger.exception(
            "SQL transform legacy execution failed: transform=%s output=%s",
            transform.id,
            output_pg,
        )
        raise TransformExecutionError(_postgres_failure_message(exc)) from exc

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
        df=output_df,
        schema_snapshot=columns_meta,
        idempotency_key=f"sql-transform:{transform.id}:tx:{uuid.uuid4()}",
        message=f"sql transform {transform.id}",
        downstream_policy=downstream_policy,
        materialization_context=materialization_context,
        skip_unchanged=True,
    )
    session.refresh(datatable)
    output_id = datatable.id

    # Stamp last_run_at + emit lineage. One call per executor so
    # a future executor inherits the full
    # fan-out by calling the same helper instead of remembering
    # to add the inline shim.
    from backend.core.transforms.lineage import finalize_transform_run

    finalize_transform_run(
        session,
        transform,
        output_asset_kind="datatable",
        output_asset_id=output_id,
        row_count=row_count,
        output_transaction_id=datatable.live_transaction_id,
        downstream_policy=downstream_policy,
        resolved_input_assets=resolved_input_assets,
        materialization_context=materialization_context,
    )

    logger.info(
        "SQL transform materialized via legacy CTAS: id=%s output=%s rows=%d",
        transform.id,
        output_pg,
        row_count,
    )
    return TransformResult(
        output_datatable_id=output_id,
        pg_table_name=output_pg,
        row_count=row_count,
        columns=columns_meta,
    )


__all__ = [
    "_execute_via_postgres_legacy",
    "_materialize_duckdb_arrow_result",
    "_sql_output_frame",
]
