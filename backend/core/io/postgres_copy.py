"""Postgres COPY helpers for high-volume backend value buffers."""

from __future__ import annotations

import io
import json
import re
import uuid
from collections.abc import Iterable, Iterator, Mapping, Sequence
from datetime import date, datetime
from decimal import Decimal
from time import perf_counter
from typing import IO, Any, cast

from psycopg2.extensions import TRANSACTION_STATUS_INERROR
from sqlalchemy import Table, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.sql.type_api import TypeEngine
from sqlmodel import Session

from backend.core.observability.sql_operation_counter import record_raw_sql_elapsed

_SQL_IDENTIFIER_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def copy_buffer_into(
    cursor: Any,
    *,
    table_sql: str,
    column_sql: str,
    buffer: IO[str] | IO[bytes],
    binary: bool = False,
) -> None:
    """Stream a COPY buffer (text format, or binary) into ``table_sql``.

    ``table_sql`` and ``column_sql`` are already quoted SQL.

    Postgres refuses ``COPY FROM`` into a table whose row-level security
    applies to the caller, whatever the policy says. For such a table the
    buffer is copied into a temporary table holding only the listed columns and
    moved with ``INSERT ... SELECT``, so the table's policies, defaults and
    triggers apply exactly as they would to the COPY. Tables the caller is not
    policed on (the schema owner, exempt tables) keep the direct COPY.
    """

    options = "WITH (FORMAT binary)" if binary else "WITH (FORMAT text)"
    started = perf_counter()
    try:
        cursor.execute("SELECT row_security_active(%s::regclass)", (table_sql,))
        if not cursor.fetchone()[0]:
            cursor.copy_expert(f"COPY {table_sql} ({column_sql}) FROM STDIN {options}", buffer)
            return
        stage = f"pg_temp.lodge_copy_stage_{uuid.uuid4().hex}"
        cursor.execute(
            f"CREATE TEMP TABLE {stage} AS SELECT {column_sql} FROM {table_sql} WITH NO DATA"
        )
        try:
            cursor.copy_expert(f"COPY {stage} ({column_sql}) FROM STDIN {options}", buffer)
            cursor.execute(
                f"INSERT INTO {table_sql} ({column_sql}) SELECT {column_sql} FROM {stage}"
            )
        finally:
            # A failed statement aborts the transaction, and rolling it back
            # discards the temporary table with everything else.
            if cursor.connection.get_transaction_status() != TRANSACTION_STATUS_INERROR:
                cursor.execute(f"DROP TABLE IF EXISTS {stage}")
    finally:
        record_raw_sql_elapsed(perf_counter() - started)


def dump_json_cell(payload: object) -> str:
    """THE serialization for a JSON cell bound for COPY.

    ``PreserializedJson`` producers must call this so their one-time
    serialization is byte-identical to what ``_prepare_mapping_cell`` would
    emit per row.
    """

    return json.dumps(payload, separators=(",", ":"), default=str)


class PreserializedJson(str):
    """A JSON document already serialized to text.

    Bulk builders that fan one source row out into many insert rows re-serialize
    the same locator/identity/emitter documents thousands of times. Wrapping the
    one-time ``json.dumps`` result in this type lets ``copy_insert_mapping_rows``
    pass it straight through for a ``json_columns`` member instead of calling
    ``json.dumps`` again per row. For non-JSON columns it behaves as its str.
    """

    __slots__ = ()


def copy_insert_values(
    session: Session,
    *,
    table: Table,
    values: Sequence[Mapping[str, Any]],
) -> int:
    """Insert value dictionaries with COPY when running on psycopg2/Postgres."""

    if not values:
        return 0
    if session.get_bind().dialect.name != "postgresql":
        session.execute(table.insert(), list(values))
        return len(values)

    columns = _copy_columns(table, values)
    if not columns:
        return 0
    raw_connection = _raw_connection(session)
    if not hasattr(raw_connection, "cursor"):
        session.execute(table.insert(), list(values))
        return len(values)

    buffer = io.StringIO()
    for row in values:
        buffer.write(
            "\t".join(
                _copy_text_value(
                    row.get(column.name),
                    column_type=cast(TypeEngine[Any], column.type),
                )
                for column in columns
            )
        )
        buffer.write("\n")
    buffer.seek(0)

    table_name = session.get_bind().dialect.identifier_preparer.format_table(table)
    column_names = ", ".join(
        session.get_bind().dialect.identifier_preparer.quote(column.name)
        for column in columns
    )
    with raw_connection.cursor() as cursor:
        copy_buffer_into(cursor, table_sql=table_name, column_sql=column_names, buffer=buffer)
    return len(values)


def copy_insert_text_rows(
    session: Session,
    *,
    table_name: str,
    column_names: Sequence[str],
    rows: Sequence[Sequence[Any]],
) -> int:
    """COPY raw row values into a named table when running on psycopg2/Postgres."""

    if not rows:
        return 0
    table_name = _validate_sql_identifier(table_name)
    column_names = [_validate_sql_identifier(column_name) for column_name in column_names]
    if session.get_bind().dialect.name != "postgresql":
        return _execute_insert_text_rows(
            session,
            table_name=table_name,
            column_names=column_names,
            rows=rows,
        )

    raw_connection = _raw_connection(session)
    if not hasattr(raw_connection, "cursor"):
        return _execute_insert_text_rows(
            session,
            table_name=table_name,
            column_names=column_names,
            rows=rows,
        )

    buffer = io.StringIO()
    for row in rows:
        buffer.write(
            "\t".join(r"\N" if value is None else _copy_escape(str(value)) for value in row)
        )
        buffer.write("\n")
    buffer.seek(0)

    quoted_column_names = ", ".join(
        session.get_bind().dialect.identifier_preparer.quote(column_name)
        for column_name in column_names
    )
    with raw_connection.cursor() as cursor:
        copy_buffer_into(
            cursor, table_sql=table_name, column_sql=quoted_column_names, buffer=buffer
        )
    return len(rows)


def copy_insert_mapping_rows(
    session: Session,
    *,
    table_name: str,
    column_names: Sequence[str],
    rows: Iterable[Mapping[str, Any]],
    json_columns: Iterable[str] = (),
) -> int:
    """COPY mapping rows without first materializing tuple rows."""

    table_name = _validate_sql_identifier(table_name)
    column_names = tuple(_validate_sql_identifier(column_name) for column_name in column_names)
    json_columns = frozenset(_validate_sql_identifier(column) for column in json_columns)
    invalid_json_columns = json_columns.difference(column_names)
    if invalid_json_columns:
        raise ValueError(f"json columns are not insert columns: {sorted(invalid_json_columns)!r}")

    # A row key with no matching insert column would be silently dropped —
    # the value was computed and buffered but never persisted. Missing keys
    # stay legal (NULL / server default is a deliberate choice); extra keys
    # are always a drifted column list.
    known_columns = frozenset(column_names)

    def _reject_dropped_keys(source: Iterable[Mapping[str, Any]]) -> Iterator[Mapping[str, Any]]:
        for row in source:
            extra = row.keys() - known_columns
            if extra:
                raise ValueError(
                    f"mapping row keys {sorted(extra)!r} are not insert columns "
                    f"of {table_name}; their values would be silently dropped"
                )
            yield row

    rows = _reject_dropped_keys(rows)

    if session.get_bind().dialect.name != "postgresql":
        row_dicts = [
            {
                column_name: _prepare_mapping_cell(
                    row.get(column_name),
                    json_column=column_name in json_columns,
                )
                for column_name in column_names
            }
            for row in rows
        ]
        if not row_dicts:
            return 0
        return _execute_insert_mapping_rows(
            session,
            table_name=table_name,
            column_names=column_names,
            rows=row_dicts,
        )

    raw_connection = _raw_connection(session)
    if not hasattr(raw_connection, "cursor"):
        row_dicts = [
            {
                column_name: _prepare_mapping_cell(
                    row.get(column_name),
                    json_column=column_name in json_columns,
                )
                for column_name in column_names
            }
            for row in rows
        ]
        if not row_dicts:
            return 0
        return _execute_insert_mapping_rows(
            session,
            table_name=table_name,
            column_names=column_names,
            rows=row_dicts,
        )

    buffer = io.StringIO()
    column_specs = tuple(
        (column_name, column_name in json_columns) for column_name in column_names
    )
    copy_escape = _copy_escape
    null_value = r"\N"
    prepare_cell = _prepare_mapping_cell
    write = buffer.write
    count = 0
    for row in rows:
        first_column = True
        for column_name, json_column in column_specs:
            if first_column:
                first_column = False
            else:
                write("\t")
            value = prepare_cell(row.get(column_name), json_column=json_column)
            write(null_value if value is None else copy_escape(str(value)))
        write("\n")
        count += 1
    if count == 0:
        return 0
    buffer.seek(0)

    quoted_column_names = ", ".join(
        session.get_bind().dialect.identifier_preparer.quote(column_name)
        for column_name in column_names
    )
    with raw_connection.cursor() as cursor:
        copy_buffer_into(
            cursor, table_sql=table_name, column_sql=quoted_column_names, buffer=buffer
        )
    return count


def _validate_sql_identifier(value: str) -> str:
    if not _SQL_IDENTIFIER_RE.fullmatch(value):
        raise ValueError(f"invalid SQL identifier: {value!r}")
    return value


def _execute_insert_text_rows(
    session: Session,
    *,
    table_name: str,
    column_names: Sequence[str],
    rows: Sequence[Sequence[Any]],
) -> int:
    placeholders = ", ".join(f":{column_name}" for column_name in column_names)
    row_dicts = [
        {column_name: row[index] for index, column_name in enumerate(column_names)}
        for row in rows
    ]
    session.execute(
        text(f"INSERT INTO {table_name} ({', '.join(column_names)}) VALUES ({placeholders})"),
        row_dicts,
    )
    return len(rows)


def _execute_insert_mapping_rows(
    session: Session,
    *,
    table_name: str,
    column_names: Sequence[str],
    rows: Sequence[Mapping[str, Any]],
) -> int:
    placeholders = ", ".join(f":{column_name}" for column_name in column_names)
    session.execute(
        text(f"INSERT INTO {table_name} ({', '.join(column_names)}) VALUES ({placeholders})"),
        list(rows),
    )
    return len(rows)


def _copy_columns(
    table: Table,
    values: Sequence[Mapping[str, Any]],
) -> list[Any]:
    supplied = set().union(*(row.keys() for row in values))
    return [column for column in table.columns if column.name in supplied]


def _raw_connection(session: Session) -> Any:
    connection = session.connection().connection
    if hasattr(connection, "driver_connection"):
        return connection.driver_connection
    if hasattr(connection, "connection"):
        return connection.connection
    return connection


def _copy_text_value(value: Any, *, column_type: TypeEngine[Any]) -> str:
    if value is None:
        return r"\N"
    if isinstance(column_type, ARRAY):
        value = _copy_array_literal(value)
    elif isinstance(column_type, JSONB) or isinstance(value, dict | list):
        value = json.dumps(value, separators=(",", ":"), default=str)
    elif isinstance(value, bool):
        value = "true" if value else "false"
    elif isinstance(value, datetime | date):
        value = value.isoformat()
    elif isinstance(value, Decimal):
        value = str(value)
    else:
        value = str(value)
    return _copy_escape(value)


def _prepare_mapping_cell(value: Any, *, json_column: bool) -> Any:
    if value is None:
        return None
    if json_column:
        if type(value) is PreserializedJson:
            return value
        return dump_json_cell(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    return value


def _copy_array_literal(value: Any) -> str:
    if value is None:
        return r"\N"
    if not isinstance(value, list | tuple):
        value = [value]
    return "{" + ",".join(_copy_array_item(item) for item in value) + "}"


def _copy_array_item(value: Any) -> str:
    if value is None:
        return "NULL"
    return '"' + str(value).replace("\\", "\\\\").replace('"', '\\"') + '"'


#: Postgres cannot store a NUL in text or jsonb -- not escaped, not at all.
#: It arrives two ways: as a real 0x00 character, and as the six-character
#: escape ``\u0000`` inside JSON text bound for a jsonb column, which the
#: server rejects with UntranslatableCharacter when it parses the value.
_NUL_ESCAPE_RE = re.compile(r"\\+u0000", re.IGNORECASE)


def strip_unstorable(value: str) -> str:
    """Drop what Postgres will refuse, before COPY escaping runs.

    Must precede escaping: doubling backslashes first turns ``\u0000`` into
    ``\\u0000``, which COPY unescapes straight back to the sequence the server
    rejects. OCR'd scans produce these regularly, and one of them failing a
    COPY takes down a whole resolution run -- a 5h50m organization pass died
    this way after all its judge work was already done.
    """

    if "\x00" in value:
        value = value.replace("\x00", "")
    if "u0000" in value.lower():
        value = _NUL_ESCAPE_RE.sub("", value)
    return value


def scrub_unstorable(payload: Any) -> Any:
    """Recursively drop NULs from anything bound for text or jsonb.

    The COPY writer sanitises its own buffer, but the ORM binds jsonb directly
    and never passes through it, so the same bad byte failed the same run
    through a different door. Callers that build payloads from source text
    should scrub once, here, rather than each write path learning the lesson
    separately.
    """

    if isinstance(payload, str):
        return strip_unstorable(payload)
    if isinstance(payload, dict):
        return {scrub_unstorable(k): scrub_unstorable(v) for k, v in payload.items()}
    if isinstance(payload, (list, tuple)):
        return type(payload)(scrub_unstorable(v) for v in payload)
    return payload


#: One C-level scan deciding whether a cell needs any escaping at all. The
#: overwhelming majority of cells (ids, numbers, plain names) contain none of
#: COPY's special characters and no NUL residue, and the previous
#: unconditional nine-pass replace chain was the single largest CPU sink in
#: bulk materialization (132M str.replace calls for a 30k-row run). The
#: pattern matches every character the slow path would touch, plus the
#: ``u0000`` substring that gates NUL-escape stripping.
_COPY_ESCAPE_NEEDED_RE = re.compile(r"[\\\b\f\t\n\r\v\x00]|u0000", re.IGNORECASE)


def _copy_escape(value: str) -> str:
    if _COPY_ESCAPE_NEEDED_RE.search(value) is None:
        return value
    value = strip_unstorable(value)
    return (
        value.replace("\\", "\\\\")
        .replace("\b", "\\b")
        .replace("\f", "\\f")
        .replace("\t", "\\t")
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\v", "\\v")
    )
