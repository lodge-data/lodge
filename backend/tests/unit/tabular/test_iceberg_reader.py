"""Reader-layer tests for the Iceberg DataTable storage engine.

The read seam dispatches on storage_format: iceberg tables stream a snapshot
(pinned via iceberg_snapshot_id) into a DuckDB temp table; native tables keep
the Parquet path. These tests pin the load-bearing properties:

- parity: an iceberg table reads back the same rows as a native table from the
  same data, across query_datatable / read_datatable_rows / query_multi_table /
  read_datatable_arrow / tiered_read.read_rows;
- time-travel: a read pinned to an older transaction sees the old snapshot;
- correctness: a self-join works (the temp table is re-readable — a one-shot
  batch reader would silently return wrong results);
- SECURITY: the enable_external_access=false lockdown still holds on the iceberg
  connection (a crafted read_csv is rejected, not served).
"""

from __future__ import annotations

import builtins
import uuid

import pandas as pd
import pytest
from sqlalchemy import create_engine, text
from sqlmodel import Session

import backend.core.tables.iceberg as iceberg_pkg
from backend.config import Settings
from backend.core.tables.duckdb import (
    QueryExecutionError,
    query_datatable,
    query_multi_table,
    read_datatable_arrow,
    read_datatable_rows,
)
from backend.core.tables.iceberg import get_catalog
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.core.tables.storage.tiered_read import read_rows
from backend.core.tables.transactions import commit_snapshot
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import (
    STORAGE_FORMAT_ICEBERG,
    STORAGE_FORMAT_NATIVE,
    DataTable,
)

pytestmark = pytest.mark.integration

_CATALOG_SCHEMA = "iceberg_reader_test"
_SCHEMA = [{"name": "id", "type": "BIGINT"}, {"name": "label", "type": "TEXT"}]


@pytest.fixture
def iceberg_catalog(database_url: str, tmp_path, monkeypatch, engine):
    cfg = Settings(
        iceberg_enabled=True,
        object_storage_backend="local",
        object_storage_local_root=str(tmp_path / "objstore"),
        iceberg_warehouse_prefix="iceberg",
        iceberg_catalog_schema=_CATALOG_SCHEMA,
        iceberg_catalog_name="lodge_test",
        database_url=database_url,
    )
    catalog = get_catalog(cfg)
    monkeypatch.setattr(iceberg_pkg, "get_catalog", lambda *a, **k: catalog)
    monkeypatch.setattr(
        "backend.modules.metering.operation.get_control_session", lambda: Session(engine)
    )
    monkeypatch.setattr(
        "backend.modules.object_storage.capacity.get_control_session", lambda: Session(engine)
    )
    yield catalog
    sync = database_url.replace("+asyncpg", "")
    engine = create_engine(sync)
    try:
        with engine.begin() as conn:
            conn.execute(text(f'DROP SCHEMA IF EXISTS "{_CATALOG_SCHEMA}" CASCADE'))
    finally:
        engine.dispose()


def _make_iceberg_dt(session: Session, project: Project, *, name: str) -> DataTable:
    dt = DataTable(
        project_id=project.id,
        display_name=name,
        pg_table_name=f"data_{project.id.hex[:8]}_{uuid.uuid4().hex[:8]}",
        columns=_SCHEMA,
        row_count=0,
        storage_format=STORAGE_FORMAT_ICEBERG,
    )
    session.add(dt)
    session.commit()
    session.refresh(dt)
    return dt


def _seed(session: Session, dt: DataTable, df: pd.DataFrame, key: str) -> None:
    commit_snapshot(
        session, datatable_id=dt.id, df=df, schema_snapshot=_SCHEMA, idempotency_key=key
    )
    session.commit()
    session.refresh(dt)


# --------------------------------------------------------------------------- #
# Single-table reads
# --------------------------------------------------------------------------- #


def test_query_datatable_reads_iceberg(db_session, project, iceberg_catalog):
    dt = _make_iceberg_dt(db_session, project, name="q")
    _seed(db_session, dt, pd.DataFrame({"id": [1, 2, 3], "label": ["a", "b", "c"]}), "s")

    result = query_datatable(db_session, dt, "SELECT id, label FROM dt ORDER BY id")
    assert result.columns == ["id", "label"]
    assert [r["id"] for r in result.rows] == [1, 2, 3]
    assert [r["label"] for r in result.rows] == ["a", "b", "c"]


def test_read_datatable_rows_limit_pushdown(db_session, project, iceberg_catalog):
    dt = _make_iceberg_dt(db_session, project, name="lim")
    _seed(db_session, dt, pd.DataFrame({"id": [1, 2, 3, 4, 5], "label": list("abcde")}), "s")

    result = read_datatable_rows(db_session, dt, limit=2)
    assert len(result.rows) == 2


def test_read_datatable_arrow_iceberg(db_session, project, iceberg_catalog):
    dt = _make_iceberg_dt(db_session, project, name="arrow")
    _seed(db_session, dt, pd.DataFrame({"id": [1, 2], "label": ["a", "b"]}), "s")

    table = read_datatable_arrow(db_session, dt)
    assert table.num_rows == 2
    assert set(table.column_names) == {"id", "label"}
    capped = read_datatable_arrow(db_session, dt, row_cap=1)
    assert capped.num_rows == 1


def test_tiered_read_serves_iceberg_transaction(db_session, project, iceberg_catalog):
    dt = _make_iceberg_dt(db_session, project, name="tiered")
    _seed(db_session, dt, pd.DataFrame({"id": [7, 8], "label": ["x", "y"]}), "s")

    result = read_rows(db_session, dt)
    assert result.source == "transaction"
    assert sorted(r["id"] for r in result.rows) == [7, 8]


def test_tiered_read_iceberg_transaction_does_not_require_duckdb(
    db_session, project, iceberg_catalog, monkeypatch
):
    dt = _make_iceberg_dt(db_session, project, name="tiered-no-duckdb")
    _seed(db_session, dt, pd.DataFrame({"id": [7, 8], "label": ["x", "y"]}), "s")

    real_import = builtins.__import__

    def reject_duckdb_import(name, *args, **kwargs):
        if name == "duckdb":
            raise ModuleNotFoundError("No module named 'duckdb'")
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", reject_duckdb_import)

    result = read_rows(db_session, dt)

    assert result.source == "transaction"
    assert sorted(r["id"] for r in result.rows) == [7, 8]


# --------------------------------------------------------------------------- #
# Multi-table + self-join (re-readable temp table)
# --------------------------------------------------------------------------- #


def test_query_multi_table_iceberg(db_session, project, iceberg_catalog):
    a = _make_iceberg_dt(db_session, project, name="ma")
    b = _make_iceberg_dt(db_session, project, name="mb")
    _seed(db_session, a, pd.DataFrame({"id": [1, 2], "label": ["a", "b"]}), "sa")
    _seed(db_session, b, pd.DataFrame({"id": [2, 3], "label": ["b", "c"]}), "sb")

    sql = f'SELECT count(*) AS n FROM "{a.pg_table_name}" JOIN "{b.pg_table_name}" USING (id)'
    result = query_multi_table(db_session, sql, [a, b])
    assert result.rows[0]["n"] == 1  # only id=2 matches


def test_self_join_is_correct_temp_table_rereadable(db_session, project, iceberg_catalog):
    # A one-shot batch reader would be exhausted by the first scan and the
    # second reference would read zero rows -> wrong result. The temp table is
    # re-readable, so the self-join sees every row twice.
    dt = _make_iceberg_dt(db_session, project, name="selfjoin")
    _seed(db_session, dt, pd.DataFrame({"id": [1, 2, 3], "label": ["a", "b", "c"]}), "s")

    result = query_datatable(db_session, dt, "SELECT count(*) AS n FROM dt a JOIN dt b USING (id)")
    assert result.rows[0]["n"] == 3


# --------------------------------------------------------------------------- #
# Time-travel
# --------------------------------------------------------------------------- #


def test_time_travel_reads_old_snapshot(db_session, project, iceberg_catalog):
    from sqlmodel import select

    from backend.models.tables.transactions import DataTableTransaction

    dt = _make_iceberg_dt(db_session, project, name="tt")
    _seed(db_session, dt, pd.DataFrame({"id": [1, 2], "label": ["a", "b"]}), "v1")
    v1_tx = dt.live_transaction_id
    _seed(db_session, dt, pd.DataFrame({"id": [1, 2, 3], "label": ["a", "b", "c"]}), "v2")
    v2_tx = dt.live_transaction_id
    assert v1_tx != v2_tx

    # Live read sees 3 rows; pinned read of v1 sees the old 2-row snapshot.
    live = query_datatable(db_session, dt, "SELECT count(*) AS n FROM dt")
    assert live.rows[0]["n"] == 3
    pinned = query_datatable(db_session, dt, "SELECT count(*) AS n FROM dt", transaction_id=v1_tx)
    assert pinned.rows[0]["n"] == 2

    # Sanity: the two transactions carry distinct iceberg snapshot ids.
    txs = db_session.scalars(
        select(DataTableTransaction).where(DataTableTransaction.datatable_id == dt.id)
    ).all()
    snap_ids = {t.iceberg_snapshot_id for t in txs}
    assert len([s for s in snap_ids if s is not None]) == 2


# --------------------------------------------------------------------------- #
# Parity with native
# --------------------------------------------------------------------------- #


def test_iceberg_matches_native_read(db_session, project, iceberg_catalog):
    df = pd.DataFrame({"id": [10, 20, 30], "label": ["x", "y", "z"]})

    ice = _make_iceberg_dt(db_session, project, name="parity-ice")
    _seed(db_session, ice, df, "s")

    native = DataTable(
        project_id=project.id,
        display_name="parity-native",
        pg_table_name=f"data_{project.id.hex[:8]}_{uuid.uuid4().hex[:8]}",
        columns=_SCHEMA,
        row_count=0,
        storage_format=STORAGE_FORMAT_NATIVE,
    )
    db_session.add(native)
    db_session.commit()
    db_session.refresh(native)
    _seed(db_session, native, df, "s")

    ice_rows = read_rows(db_session, ice).rows
    native_rows = read_rows(db_session, native).rows
    assert sorted(r["id"] for r in ice_rows) == sorted(r["id"] for r in native_rows) == [10, 20, 30]
    assert {r["label"] for r in ice_rows} == {r["label"] for r in native_rows} == {"x", "y", "z"}


# --------------------------------------------------------------------------- #
# SECURITY: the lockdown still holds on the iceberg connection
# --------------------------------------------------------------------------- #


def test_iceberg_connection_blocks_external_file_read(
    db_session, project, iceberg_catalog, tmp_path
):
    dt = _make_iceberg_dt(db_session, project, name="sec")
    _seed(db_session, dt, pd.DataFrame({"id": [1], "label": ["a"]}), "s")

    secret = tmp_path / "secret.csv"
    secret.write_text("col\nsensitive-value\n")

    # enable_external_access=false must still reject DuckDB file reads on the
    # iceberg connection — PyIceberg reads the warehouse via its own FileIO, so
    # the lockdown is unchanged from the native path.
    with pytest.raises(QueryExecutionError):
        query_datatable(db_session, dt, f"SELECT * FROM read_csv_auto('{secret}')")


# --------------------------------------------------------------------------- #
# End-to-end: create_table_from_dataframe (iceberg) then read it back
# --------------------------------------------------------------------------- #


def test_create_then_read_iceberg_end_to_end(db_session, project, iceberg_catalog, monkeypatch):
    from backend.config import settings as global_settings

    monkeypatch.setattr(global_settings, "iceberg_enabled", True)
    monkeypatch.setattr(global_settings, "new_table_storage_format", "iceberg")
    dt = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="e2e",
        df=pd.DataFrame({"id": [1, 2, 3], "label": ["a", "b", "c"]}),
        source_filename="e2e.csv",
    )
    db_session.refresh(dt)
    assert dt.storage_format == STORAGE_FORMAT_ICEBERG

    result = read_rows(db_session, dt, limit=10)
    assert result.source == "transaction"
    assert sorted(r["id"] for r in result.rows) == [1, 2, 3]
    # __row_id is injected by the orchestrator but hidden from the read.
    assert "__row_id" not in result.columns
