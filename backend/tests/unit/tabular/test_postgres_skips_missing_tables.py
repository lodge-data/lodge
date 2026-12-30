"""A Postgres table that is gone or unreadable is skipped, not fatal."""

from __future__ import annotations

from typing import Any

import pytest
from psycopg2 import errors as pg_errors

from backend.core.connectors.sources.base import SyncMode
from backend.core.connectors.sources.errors import ConnectorErrorKind
from backend.core.connectors.sources.postgres import PostgresSchemaError, PostgresSource

pytestmark = pytest.mark.unit

COLUMNS = [("id", "integer"), ("updated_at", "timestamp with time zone")]


class _Cursor:
    """Answers the column lookup per table: a column list, [], or an exception to raise."""

    def __init__(self, columns_by_table: dict[str, Any]) -> None:
        self._columns_by_table = columns_by_table
        self._rows: list[tuple] = []

    def __enter__(self) -> "_Cursor":
        return self

    def __exit__(self, *args: object) -> None:
        return None

    def execute(self, query: Any, params: Any = None) -> None:
        if "information_schema.columns" in str(query):
            answer = self._columns_by_table[params[1]]
            if isinstance(answer, BaseException):
                raise answer
            self._rows = list(answer)
        elif "indisprimary" in str(query):
            self._rows = [("id",)]
        else:
            self._rows = []

    def fetchall(self) -> list[tuple]:
        rows, self._rows = self._rows, []
        return rows


class _Connection:
    def __init__(self, cursor: _Cursor) -> None:
        self._cursor = cursor
        self.rollbacks = 0

    def cursor(self) -> _Cursor:
        return self._cursor

    def rollback(self) -> None:
        self.rollbacks += 1

    def close(self) -> None:
        return None


def _source(columns_by_table: dict[str, Any]) -> tuple[PostgresSource, _Connection]:
    config = {
        "host": "localhost",
        "database": "db",
        "username": "reader",
        "tables": list(columns_by_table),
    }
    source = PostgresSource({"password": "not-a-real-secret"}, config)
    connection = _Connection(_Cursor(columns_by_table))
    source._connect = lambda: connection  # type: ignore[method-assign]
    return source, connection


def test_a_missing_table_is_skipped_and_the_others_still_sync() -> None:
    source, _ = _source({"orders": COLUMNS, "dropped": [], "users": COLUMNS})

    streams = source.streams()

    assert [stream.name for stream in streams] == ["orders", "users"]
    skipped = list(source.skipped_items)
    assert [(item.kind, item.item) for item in skipped] == [("Postgres table", "dropped")]
    assert "remove the table" in skipped[0].reason


def test_a_table_the_user_cannot_read_is_skipped_and_the_transaction_reset() -> None:
    denied = pg_errors.InsufficientPrivilege("permission denied")
    source, connection = _source({"secret": denied, "users": COLUMNS})

    streams = source.streams()

    assert [stream.name for stream in streams] == ["users"]
    assert "secret" in source.skipped_items
    assert connection.rollbacks == 1


def test_every_table_missing_still_fails_and_names_them() -> None:
    source, _ = _source({"a": [], "b": []})

    with pytest.raises(PostgresSchemaError, match=r"any of the selected Postgres tables \(a, b\)"):
        source.streams()

    error = PostgresSource.categorize_error(PostgresSchemaError("x"))
    assert error.kind == ConnectorErrorKind.SCHEMA_MISMATCH.value


def test_a_table_without_a_cursor_field_still_fails_the_sync() -> None:
    source, _ = _source({"orders": COLUMNS, "notes": [("body", "text")]})

    with pytest.raises(PostgresSchemaError, match="notes has no cursor field"):
        source.streams()


def test_a_lost_connection_is_not_swallowed() -> None:
    source, _ = _source({"orders": COLUMNS})

    def refuse() -> Any:
        raise ConnectionError("database unreachable")

    source._connect = refuse  # type: ignore[method-assign]
    with pytest.raises(ConnectionError):
        source.streams()
    assert len(source.skipped_items) == 0


def test_a_skipped_table_adds_no_rows_to_finalize() -> None:
    # Rows already materialized from a skipped table are never touched: finalize
    # only upserts the streams that read this sync and has no delete step.
    source, _ = _source({"orders": COLUMNS, "dropped": []})
    source.streams()
    assert source._accumulator == {}
    assert (
        source.finalize_sync(session_factory=None, connector=None, processed_document_ids=[]) == {}
    )


def _refuse_reads_of(source: PostgresSource, refusals: dict[str, BaseException]) -> list[Any]:
    """The source's streams, each table's SELECT raising its refusal; the others return one row."""
    streams = source.streams()
    for stream in streams:
        refusal = refusals.get(stream.name)

        def fetch(after: Any, limit: int, refusal: BaseException | None = refusal) -> list[dict]:
            if refusal is not None:
                raise refusal
            return [] if after is not None else [{"id": 1, "updated_at": "2026-01-01"}]

        stream._fetch_batch_sync = fetch  # type: ignore[attr-defined]
    return streams


async def _read(stream: Any) -> list[dict]:
    return [r.data async for r in stream.read_records(SyncMode.INCREMENTAL, None)]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "refusal",
    [pg_errors.InsufficientPrivilege("permission denied"), pg_errors.UndefinedTable("gone")],
)
async def test_a_table_refused_while_reading_is_skipped_and_the_others_still_read(refusal) -> None:
    source, _ = _source({"orders": COLUMNS, "users": COLUMNS})
    orders, users = _refuse_reads_of(source, {"orders": refusal})

    assert await _read(orders) == []
    assert await _read(users) == [{"id": 1, "updated_at": "2026-01-01"}]
    assert [(item.kind, item.item) for item in source.skipped_items] == [
        ("Postgres table", "orders")
    ]


@pytest.mark.asyncio
async def test_every_table_refused_while_reading_fails_and_names_them() -> None:
    denied = pg_errors.InsufficientPrivilege("permission denied")
    source, _ = _source({"orders": COLUMNS, "users": COLUMNS})
    orders, users = _refuse_reads_of(source, {"orders": denied, "users": denied})

    await _read(orders)
    with pytest.raises(PostgresSchemaError, match=r"Postgres tables \(orders, users\)"):
        await _read(users)


@pytest.mark.asyncio
async def test_a_query_timeout_while_reading_still_fails() -> None:
    source, _ = _source({"orders": COLUMNS, "users": COLUMNS})
    orders, _users = _refuse_reads_of(source, {"orders": pg_errors.QueryCanceled("timeout")})

    with pytest.raises(pg_errors.QueryCanceled):
        await _read(orders)
    assert len(source.skipped_items) == 0
