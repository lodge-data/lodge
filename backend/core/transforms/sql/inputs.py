"""DuckDB input registration paths for SQL transforms."""

from __future__ import annotations

import logging
import uuid
from collections.abc import Generator
from contextlib import closing
from typing import TYPE_CHECKING, Any

from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session

from backend.core.transforms.errors import TransformExecutionError
from backend.core.transforms.incremental import IncrementalInputs
from backend.core.transforms.sql.missing_columns import explain_missing_column
from backend.core.transforms.sql.validation import (
    _MSG_EXEC_FAILED,
    _user_attributable_sql_message,
)
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform

if TYPE_CHECKING:
    from backend.core.transforms.input_resolution import (
        ResolvedTransformInput,
    )

logger = logging.getLogger(__name__)


def _sql_failure(
    session: Session, exc: BaseException, inputs: list[tuple[str, DataTable]]
) -> TransformExecutionError:
    """The caller-facing error for a DuckDB failure, naming a vanished input column."""
    message = _user_attributable_sql_message("SQL execution failed", exc)
    try:
        explanation = explain_missing_column(session, message, inputs)
    except SQLAlchemyError:
        logger.exception("Could not explain a missing SQL transform column")
        explanation = None
    return TransformExecutionError(f"{explanation} ({message})" if explanation else message)


def _sql_input_alias(entry: ResolvedTransformInput) -> str | None:
    if "columns" in entry.source_entry and (
        entry.datatable is None or not isinstance(entry.source_entry.get("name"), str)
    ):
        raise TransformExecutionError("SQL input columns require a named DataTable input")
    if entry.datatable is not None and not isinstance(entry.source_entry.get("name"), str):
        return None
    return entry.name.lower() if entry.name else None


def _sql_input_columns(entry: ResolvedTransformInput) -> list[str] | None:
    if "columns" not in entry.source_entry:
        return None
    columns = entry.source_entry["columns"]
    if (
        not isinstance(columns, list)
        or not columns
        or any(not isinstance(name, str) or not name.strip() for name in columns)
        or len({name.casefold() for name in columns}) != len(columns)
    ):
        raise TransformExecutionError(
            f"SQL input {entry.name!r} columns must be a non-empty list of unique column names"
        )
    return columns


def _query_via_duckdb(
    session: Session,
    transform: Transform,
    select_sql: str,
    referenced_dts: list[DataTable],
    *,
    max_rows: int | None = None,
) -> tuple[Any, dict[uuid.UUID, uuid.UUID | None]]:
    """Run the SELECT over the input DataTables' Parquet blobs.

    Returns ``(arrow_result, input_transaction_ids)``. ``max_rows`` caps the
    result for debug previews.
    """
    from backend.core.tables.duckdb import (
        DuckDBQueryError,
        query_multi_table_arrow,
    )

    input_transaction_ids = {table.id: table.live_transaction_id for table in referenced_dts}
    try:
        arrow_result = query_multi_table_arrow(
            session,
            select_sql,
            referenced_dts,
            transaction_overrides={
                table_id: transaction_id
                for table_id, transaction_id in input_transaction_ids.items()
                if transaction_id is not None
            },
            max_rows=max_rows,
        )
    except DuckDBQueryError as exc:
        logger.exception(
            "SQL transform DuckDB execution failed: transform=%s",
            transform.id,
        )
        # The user wrote the SELECT and chose the input tables;
        # when DuckDB rejects with a binder/parser/catalog/
        # conversion error, the message is user-attributable and
        # safe to surface. Other failure modes (IO, internal) keep
        # the generic "see server logs" message.
        raise _sql_failure(
            session, exc, [(table.pg_table_name, table) for table in referenced_dts]
        ) from exc
    return arrow_result, input_transaction_ids


def _query_via_registered_inputs(
    session: Session,
    transform: Transform,
    select_sql: str,
    referenced_inputs: list[ResolvedTransformInput],
    referenced_dts: list[DataTable],
    *,
    incremental: IncrementalInputs | None = None,
    max_rows: int | None = None,
) -> tuple[Any, dict[uuid.UUID, uuid.UUID | None]]:
    """Run the SELECT over resolved input aliases plus physical DataTables.

    Returns ``(arrow_result, input_transaction_ids)``. With ``incremental``, a
    DataTable input reads only its given new rows. ``max_rows`` caps the
    result for debug previews.
    """
    from backend.core.tables.duckdb import (
        DuckDBQueryError,
        query_registered_arrow_inputs,
    )

    input_transaction_ids = {
        table.id: table.live_transaction_id
        for table in [
            *(entry.datatable for entry in referenced_inputs if entry.datatable is not None),
            *referenced_dts,
        ]
    }
    # The tables DuckDB actually saw, by the name the SQL uses for each.
    registered_tables: list[tuple[str, DataTable]] = []
    try:
        import pyarrow as pa

        from backend.core.transforms.sql.stream_inputs import stream_sql_input

        def inputs() -> Generator[tuple[str, pa.Table | pa.RecordBatchReader], None, None]:
            seen_names: set[str] = set()
            for entry in referenced_inputs:
                name = _sql_input_alias(entry)
                if name is None:
                    continue
                if name in seen_names:
                    raise TransformExecutionError(f"Duplicate SQL input alias: {name!r}")
                seen_names.add(name)
                new_rows = (
                    incremental.frame_for(entry.datatable.id)
                    if incremental is not None and entry.datatable is not None
                    else None
                )
                if new_rows is not None:
                    yield name, pa.Table.from_pandas(new_rows, preserve_index=False)
                elif entry.datatable is not None:
                    registered_tables.append((name, entry.datatable))
                    columns = _sql_input_columns(entry)
                    with stream_sql_input(
                        session,
                        entry.datatable,
                        name=name,
                        transaction_id=input_transaction_ids[entry.datatable.id],
                        columns=columns,
                    ) as reader:
                        yield name, reader
                elif entry.dataframe is not None:
                    yield name, pa.Table.from_pandas(entry.dataframe, preserve_index=False)
                else:
                    raise TransformExecutionError(f"Input alias {name!r} has no readable data")

            for dt in referenced_dts:
                if dt.pg_table_name in seen_names:
                    raise TransformExecutionError(
                        f"SQL input alias {dt.pg_table_name!r} conflicts with a DataTable name"
                    )
                seen_names.add(dt.pg_table_name)
                registered_tables.append((dt.pg_table_name, dt))
                new_rows = incremental.frame_for(dt.id) if incremental is not None else None
                if new_rows is not None:
                    yield dt.pg_table_name, pa.Table.from_pandas(new_rows, preserve_index=False)
                    continue
                with stream_sql_input(
                    session,
                    dt,
                    name=dt.pg_table_name,
                    transaction_id=input_transaction_ids[dt.id],
                ) as reader:
                    yield dt.pg_table_name, reader

        with closing(inputs()) as arrow_inputs:
            arrow_result = query_registered_arrow_inputs(
                select_sql, arrow_inputs, max_rows=max_rows
            )

    except DuckDBQueryError as exc:
        logger.exception(
            "SQL transform registered-input execution failed: transform=%s",
            transform.id,
        )
        raise _sql_failure(session, exc, registered_tables) from exc
    except TransformExecutionError:
        raise
    except Exception as exc:
        logger.exception(
            "SQL transform registered-input setup failed: transform=%s",
            transform.id,
        )
        raise TransformExecutionError(_MSG_EXEC_FAILED) from exc

    return arrow_result, input_transaction_ids


__all__ = [
    "_query_via_duckdb",
    "_query_via_registered_inputs",
    "_sql_input_alias",
]
