from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace
from typing import Any

import pytest

import backend.core.io.postgres_copy as postgres_copy


def test_copy_insert_mapping_rows_streams_postgres_text_copy() -> None:
    cursor = _Cursor()
    session = _Session(cursor=cursor)
    row_time = datetime(2026, 6, 9, 12, 30, tzinfo=UTC)

    inserted = postgres_copy.copy_insert_mapping_rows(
        session,
        table_name="example_rows",
        column_names=("id", "payload", "created_at", "note"),
        json_columns={"payload"},
        rows=[
            {
                "id": "row-1",
                "payload": {"key": "value"},
                "created_at": row_time,
                "note": "hello\tworld",
            },
            {
                "id": "row-2",
                "payload": None,
                "created_at": None,
                "note": "line\nbreak",
            },
        ],
    )

    assert inserted == 2
    assert cursor.sql == (
        "COPY example_rows (id, payload, created_at, note) FROM STDIN WITH (FORMAT text)"
    )
    assert cursor.payload == (
        'row-1\t{"key":"value"}\t2026-06-09T12:30:00+00:00\thello\\tworld\n'
        "row-2\t\\N\t\\N\tline\\nbreak\n"
    )


def test_copy_into_a_policed_table_stages_and_inserts() -> None:
    # Postgres refuses COPY FROM where row security applies to the caller, so
    # the rows go through a temporary stage and an INSERT the policy checks.
    cursor = _Cursor(row_security=True)

    inserted = postgres_copy.copy_insert_mapping_rows(
        _Session(cursor=cursor),
        table_name="example_rows",
        column_names=("id", "note"),
        rows=[{"id": "row-1", "note": "hello"}],
    )

    assert inserted == 1
    probe, create, insert, drop = cursor.statements
    assert probe == "SELECT row_security_active(%s::regclass)"
    stage = create.split()[3]
    assert stage.startswith("pg_temp.lodge_copy_stage_")
    assert create == f"CREATE TEMP TABLE {stage} AS SELECT id, note FROM example_rows WITH NO DATA"
    assert cursor.sql == f"COPY {stage} (id, note) FROM STDIN WITH (FORMAT text)"
    assert cursor.payload == "row-1\thello\n"
    assert insert == f"INSERT INTO example_rows (id, note) SELECT id, note FROM {stage}"
    assert drop == f"DROP TABLE IF EXISTS {stage}"


def test_copy_insert_mapping_rows_rejects_json_columns_outside_insert_columns() -> None:
    with pytest.raises(ValueError, match="json columns are not insert columns"):
        postgres_copy.copy_insert_mapping_rows(
            _Session(cursor=_Cursor()),
            table_name="example_rows",
            column_names=("id",),
            json_columns={"payload"},
            rows=[],
        )


def test_copy_insert_mapping_rows_rejects_row_keys_outside_insert_columns() -> None:
    # An unlisted row key means a buffered value would be silently dropped by
    # COPY (how relationship valid_from/valid_to were lost); missing keys stay
    # legal because NULL / server default is a deliberate choice.
    with pytest.raises(ValueError, match="not insert columns of example_rows"):
        postgres_copy.copy_insert_mapping_rows(
            _Session(cursor=_Cursor()),
            table_name="example_rows",
            column_names=("id",),
            rows=[{"id": "row-1", "valid_from": "dropped"}],
        )


def test_copy_insert_mapping_rows_allows_missing_row_keys() -> None:
    cursor = _Cursor()
    inserted = postgres_copy.copy_insert_mapping_rows(
        _Session(cursor=cursor),
        table_name="example_rows",
        column_names=("id", "note"),
        rows=[{"id": "row-1"}],
    )
    assert inserted == 1
    assert cursor.payload == "row-1\t\\N\n"


def test_copy_insert_mapping_rows_noops_empty_postgres_iterable() -> None:
    cursor = _Cursor()

    inserted = postgres_copy.copy_insert_mapping_rows(
        _Session(cursor=cursor),
        table_name="example_rows",
        column_names=("id",),
        rows=[],
    )

    assert inserted == 0
    assert cursor.sql is None
    assert cursor.payload is None


class _Session:
    def __init__(self, *, cursor: "_Cursor") -> None:
        preparer = SimpleNamespace(quote=lambda value: value)
        self._bind = SimpleNamespace(
            dialect=SimpleNamespace(name="postgresql", identifier_preparer=preparer)
        )
        self._cursor = cursor

    def get_bind(self) -> Any:
        return self._bind

    def connection(self) -> Any:
        raw = SimpleNamespace(cursor=lambda: self._cursor)
        return SimpleNamespace(connection=raw)


class _Cursor:
    """A psycopg2 cursor on a table row security does not apply to, unless
    ``row_security`` says it does."""

    sql: str | None = None
    payload: str | None = None

    def __init__(self, *, row_security: bool = False) -> None:
        self.row_security = row_security
        self.statements: list[str] = []
        self.connection = SimpleNamespace(get_transaction_status=lambda: 0)

    def __enter__(self) -> "_Cursor":
        return self

    def __exit__(self, *_exc: object) -> None:
        return None

    def execute(self, sql: str, _params: object = None) -> None:
        self.statements.append(sql)

    def fetchone(self) -> tuple[bool]:
        return (self.row_security,)

    def copy_expert(self, sql: str, buffer: Any) -> None:
        self.sql = sql
        self.payload = buffer.read()
