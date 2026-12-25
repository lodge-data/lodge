from __future__ import annotations

import pyarrow as pa
import pytest

import backend.core.tables.duckdb.connection as connection


def test_non_spatial_connection_skips_extension_loading(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loaded = []
    monkeypatch.setattr(connection, "_load_extensions", lambda con: loaded.append(con))

    con = connection._open_connection_with_files(
        [pa.table({"value": [1]})],
        load_spatial=False,
    )
    try:
        assert con.execute("SELECT value FROM dt").fetchone() == (1,)
    finally:
        con.close()

    assert loaded == []


def test_general_connection_loads_spatial_extension_by_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    loaded = []
    monkeypatch.setattr(connection, "_load_extensions", lambda con: loaded.append(con))

    con = connection._open_connection_with_files([pa.table({"value": [1]})])
    try:
        assert con.execute("SELECT value FROM dt").fetchone() == (1,)
    finally:
        con.close()

    assert len(loaded) == 1
