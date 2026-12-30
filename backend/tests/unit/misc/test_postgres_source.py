"""Tests for PostgresSource and PostgresTableStream.

Uses a fake psycopg2 connection/cursor to exercise:

- Config validation (missing fields, empty allowlist, non-string entries)
- Stream discovery: columns, primary key, cursor field selection
- Error when a table doesn't exist or has no discoverable cursor
- Stream read_records batching and cursor advancement
- get_updated_state datetime → ISO stringification
- SourceRegistry registration on import

psycopg2 is mocked at the module level so the tests don't need a
real Postgres server. The actual wire interaction is covered by the
end-to-end verification in the PR body (manual test against a live
Postgres instance).
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest

from backend.core.connectors.sources import SourceRegistry
from backend.core.connectors.sources.base import StreamRecord, SyncMode
from backend.core.connectors.sources.postgres import (
    PostgresConfigError,
    PostgresSchemaError,
    PostgresSource,
)
from backend.core.connectors.sources.postgres.table_stream import PostgresTableStream

pytestmark = pytest.mark.unit


def _good_config(**overrides) -> dict[str, Any]:
    cfg = {
        "host": "localhost",
        "port": 5432,
        "database": "testdb",
        "username": "reader",
        "schema": "public",
        "tables": ["users"],
    }
    cfg.update(overrides)
    return cfg


def _good_credentials(**overrides) -> dict[str, Any]:
    creds = {"password": "sentinel-password-not-a-real-secret"}
    creds.update(overrides)
    return creds


class TestRegistryRegistration:
    def test_postgres_is_registered_on_import(self):
        assert "postgres_readonly" in SourceRegistry.list_types()
        cls = SourceRegistry.get("postgres_readonly")
        assert cls is PostgresSource


class TestConfigValidation:
    def test_missing_host_raises(self):
        cfg = _good_config()
        del cfg["host"]
        with pytest.raises(PostgresConfigError, match="host"):
            PostgresSource(_good_credentials(), cfg)

    def test_missing_database_raises(self):
        cfg = _good_config()
        del cfg["database"]
        with pytest.raises(PostgresConfigError, match="database"):
            PostgresSource(_good_credentials(), cfg)

    def test_missing_username_raises(self):
        cfg = _good_config()
        del cfg["username"]
        with pytest.raises(PostgresConfigError, match="username"):
            PostgresSource(_good_credentials(), cfg)

    def test_missing_password_raises(self):
        with pytest.raises(PostgresConfigError, match="password"):
            PostgresSource({}, _good_config())

    def test_empty_tables_raises(self):
        with pytest.raises(PostgresConfigError, match="tables"):
            PostgresSource(_good_credentials(), _good_config(tables=[]))

    def test_non_list_tables_raises(self):
        with pytest.raises(PostgresConfigError, match="tables"):
            PostgresSource(_good_credentials(), _good_config(tables="users"))

    def test_non_string_table_entry_raises(self):
        with pytest.raises(PostgresConfigError, match="tables"):
            PostgresSource(_good_credentials(), _good_config(tables=["users", 123]))

    def test_defaults_populate_schema_and_port(self):
        cfg = _good_config()
        del cfg["port"]
        del cfg["schema"]
        src = PostgresSource(_good_credentials(), cfg)
        assert src._port == 5432
        assert src._schema == "public"

    def test_valid_config_constructs_cleanly(self):
        src = PostgresSource(_good_credentials(), _good_config())
        assert src.connector_type == "postgres_readonly"
        assert src._tables == ["users"]


class _FakeCursor:
    """Scripted psycopg2 cursor for stream discovery tests."""

    def __init__(self, scripted: list[tuple[str, list[tuple]]]) -> None:
        self._scripted = scripted  # list of (query_substring, result_rows)
        self._current_rows: list[tuple] = []
        self.description: list[tuple] = []
        self.executed: list[tuple] = []

    def __enter__(self) -> "_FakeCursor":
        return self

    def __exit__(self, *args) -> None:
        return None

    def execute(self, query: Any, params: Any = None) -> None:
        query_str = str(query)
        self.executed.append((query_str, params))
        for substring, rows in self._scripted:
            if substring in query_str:
                self._current_rows = list(rows)
                return
        # Generic fall-through: an empty result
        self._current_rows = []

    def fetchall(self) -> list[tuple]:
        rows = self._current_rows
        self._current_rows = []
        return rows


class _FakeConnection:
    def __init__(self, cursor: _FakeCursor) -> None:
        self._cursor = cursor

    def cursor(self) -> _FakeCursor:
        return self._cursor

    def set_session(self, **kwargs) -> None:
        return None

    def commit(self) -> None:
        return None

    def close(self) -> None:
        return None


class TestStreamDiscovery:
    def _source_with_mocked_connect(self, cursor: _FakeCursor) -> PostgresSource:
        src = PostgresSource(_good_credentials(), _good_config(tables=["users"]))
        src._connect = lambda: _FakeConnection(cursor)  # type: ignore[method-assign]
        return src

    def test_discovers_updated_at_as_cursor(self):
        cursor = _FakeCursor(
            [
                # information_schema.columns lookup
                (
                    "information_schema.columns",
                    [
                        ("id", "integer"),
                        ("name", "text"),
                        ("updated_at", "timestamp with time zone"),
                    ],
                ),
                # primary key lookup
                ("indisprimary", [("id",)]),
            ]
        )
        src = self._source_with_mocked_connect(cursor)

        streams = src.streams()

        assert len(streams) == 1
        stream = streams[0]
        assert isinstance(stream, PostgresTableStream)
        assert stream.name == "users"
        assert stream.primary_key == "id"
        assert stream.cursor_field == "updated_at"

    def test_falls_back_to_created_at_when_no_updated_at(self):
        cursor = _FakeCursor(
            [
                (
                    "information_schema.columns",
                    [("id", "integer"), ("created_at", "timestamp")],
                ),
                ("indisprimary", [("id",)]),
            ]
        )
        src = self._source_with_mocked_connect(cursor)
        streams = src.streams()
        assert streams[0].cursor_field == "created_at"

    def test_falls_back_to_numeric_id_when_no_timestamp(self):
        cursor = _FakeCursor(
            [
                (
                    "information_schema.columns",
                    [("id", "bigint"), ("name", "text")],
                ),
                ("indisprimary", [("id",)]),
            ]
        )
        src = self._source_with_mocked_connect(cursor)
        streams = src.streams()
        assert streams[0].cursor_field == "id"

    def test_raises_when_no_cursor_field_available(self):
        cursor = _FakeCursor(
            [
                (
                    "information_schema.columns",
                    [("name", "text"), ("uuid", "uuid")],
                ),
                ("indisprimary", [("uuid",)]),
            ]
        )
        src = self._source_with_mocked_connect(cursor)
        with pytest.raises(PostgresSchemaError, match="cursor field"):
            src.streams()

    def test_raises_when_table_does_not_exist(self):
        cursor = _FakeCursor([])  # no scripted responses → all empty
        src = self._source_with_mocked_connect(cursor)
        with pytest.raises(PostgresSchemaError, match="does not exist"):
            src.streams()

    def test_composite_primary_key_returned_as_list(self):
        cursor = _FakeCursor(
            [
                (
                    "information_schema.columns",
                    [
                        ("org_id", "integer"),
                        ("user_id", "integer"),
                        ("updated_at", "timestamp"),
                    ],
                ),
                ("indisprimary", [("org_id",), ("user_id",)]),
            ]
        )
        src = self._source_with_mocked_connect(cursor)
        streams = src.streams()
        assert streams[0].primary_key == ["org_id", "user_id"]


class TestPostgresTableStreamGetUpdatedState:
    def _make_stream(self) -> PostgresTableStream:
        src = PostgresSource(_good_credentials(), _good_config())
        return PostgresTableStream(
            source=src,
            table_name="users",
            schema="public",
            columns=["id", "name", "updated_at"],
            primary_key="id",
            cursor_field="updated_at",
        )

    def test_advances_cursor_with_string_value(self):
        stream = self._make_stream()
        state = stream.get_updated_state(None, {"id": 1, "updated_at": "2026-04-01T12:00:00"})
        assert state == {"updated_at": "2026-04-01T12:00:00"}

    def test_datetime_is_isoformat_stringified(self):
        stream = self._make_stream()
        dt = datetime(2026, 4, 1, 12, 0, 0, tzinfo=timezone.utc)
        state = stream.get_updated_state(None, {"id": 1, "updated_at": dt})
        assert isinstance(state["updated_at"], str)
        assert "2026-04-01T12:00:00" in state["updated_at"]

    def test_null_cursor_value_keeps_previous_state(self):
        stream = self._make_stream()
        prev = {"updated_at": "2026-03-01T00:00:00"}
        state = stream.get_updated_state(prev, {"id": 1, "updated_at": None})
        assert state == prev


class TestPostgresTableStreamReadRecords:
    @pytest.mark.asyncio
    async def test_read_records_yields_dicts_and_stops_at_empty_batch(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        src = PostgresSource(_good_credentials(), _good_config())
        stream = PostgresTableStream(
            source=src,
            table_name="users",
            schema="public",
            columns=["id", "updated_at"],
            primary_key="id",
            cursor_field="updated_at",
        )

        # First call returns one batch; second returns empty to end the loop.
        batches: list[list[dict[str, Any]]] = [
            [
                {"id": 1, "updated_at": "2026-04-01T10:00:00"},
                {"id": 2, "updated_at": "2026-04-01T11:00:00"},
            ],
            [],
        ]
        call_log: list[Any] = []

        def _fake_fetch(after_cursor: Any, limit: int) -> list[dict[str, Any]]:
            call_log.append(after_cursor)
            return batches.pop(0) if batches else []

        monkeypatch.setattr(stream, "_fetch_batch_sync", _fake_fetch)

        records: list[StreamRecord] = [
            r async for r in stream.read_records(sync_mode=SyncMode.INCREMENTAL, stream_state=None)
        ]

        assert len(records) == 2
        assert records[0].data["id"] == 1
        assert records[1].data["id"] == 2
        # First call had no cursor; second call was after the latest
        # record's cursor_field value.
        assert call_log[0] is None
        assert call_log[1] == "2026-04-01T11:00:00"

    @pytest.mark.asyncio
    async def test_read_records_uses_stored_cursor_on_first_batch(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        src = PostgresSource(_good_credentials(), _good_config())
        stream = PostgresTableStream(
            source=src,
            table_name="users",
            schema="public",
            columns=["id", "updated_at"],
            primary_key="id",
            cursor_field="updated_at",
        )

        call_log: list[Any] = []

        def _fake_fetch(after_cursor: Any, limit: int) -> list[dict[str, Any]]:
            call_log.append(after_cursor)
            return []  # No records — ends the loop immediately

        monkeypatch.setattr(stream, "_fetch_batch_sync", _fake_fetch)

        _ = [
            r
            async for r in stream.read_records(
                sync_mode=SyncMode.INCREMENTAL,
                stream_state={"updated_at": "2026-03-01T00:00:00"},
            )
        ]

        assert call_log == ["2026-03-01T00:00:00"]

    @pytest.mark.asyncio
    async def test_read_records_halts_on_null_cursor_value(self, monkeypatch: pytest.MonkeyPatch):
        src = PostgresSource(_good_credentials(), _good_config())
        stream = PostgresTableStream(
            source=src,
            table_name="users",
            schema="public",
            columns=["id", "updated_at"],
            primary_key="id",
            cursor_field="updated_at",
        )

        batches: list[list[dict[str, Any]]] = [
            [{"id": 1, "updated_at": None}],
            # Should never be reached
            [{"id": 2, "updated_at": "2026-04-02T00:00:00"}],
        ]

        def _fake_fetch(after_cursor: Any, limit: int) -> list[dict[str, Any]]:
            return batches.pop(0) if batches else []

        monkeypatch.setattr(stream, "_fetch_batch_sync", _fake_fetch)

        records: list[StreamRecord] = [
            r async for r in stream.read_records(sync_mode=SyncMode.INCREMENTAL, stream_state=None)
        ]

        # Stream halts after the NULL-cursor record without pulling
        # the second batch.
        assert len(records) == 1
        assert len(batches) == 1  # second batch never popped
