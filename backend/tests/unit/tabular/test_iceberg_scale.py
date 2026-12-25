"""Scale-validation tests for the Iceberg DataTable storage engine.

Proves the two things scale validation is about: the ingest parse cap is config-driven
(so a large upload isn't silently truncated at 500k), and an Iceberg table
round-trips end-to-end with MORE rows than the old native ceiling — written via
the streaming writer and read back via the streaming reader without holding the
whole table in Python memory.
"""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from sqlalchemy import create_engine, text
from sqlmodel import Session

import backend.core.ingestion.structured_tables as structured_tables
import backend.core.tables.iceberg as iceberg_pkg
from backend.config import Settings
from backend.config import settings as global_settings
from backend.core.connectors.sources.tabular_sync import TabularAppendBuffer
from backend.core.tables.duckdb import query_datatable, read_datatable_rows
from backend.core.tables.iceberg import get_catalog
from backend.core.tables.iceberg.maintenance import inspect_iceberg_maintenance
from backend.core.tables.transactions import commit_snapshot
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG, DataTable

pytestmark = pytest.mark.integration

_CATALOG_SCHEMA = "iceberg_scale_test"
_SCHEMA = [{"name": "id", "type": "BIGINT"}, {"name": "label", "type": "TEXT"}]

# Comfortably above the native MAX_ROWS (500k) ceiling, small enough to keep
# the test to a few seconds.
_SCALE_ROWS = 600_000
_LIVE_APPEND_SCALE_ROWS = 100_000


# --------------------------------------------------------------------------- #
# Ingest parse cap is config-driven
# --------------------------------------------------------------------------- #


def test_ingest_row_cap_defaults_to_500k():
    assert structured_tables._ingest_row_cap() == structured_tables.MAX_ROWS == 500_000


def test_ingest_row_cap_reads_setting(monkeypatch):
    monkeypatch.setattr(global_settings, "max_ingest_rows", 1_000_000)
    assert structured_tables._ingest_row_cap() == 1_000_000
    # 0 falls back to the default.
    monkeypatch.setattr(global_settings, "max_ingest_rows", 0)
    assert structured_tables._ingest_row_cap() == structured_tables.MAX_ROWS


def test_csv_parse_respects_raised_cap(monkeypatch):
    # A 6-row CSV with the cap lowered to 3 truncates to 3; raised to 10 reads
    # all 6 — proving the parse cap is the (now configurable) gate.
    csv = b"id,label\n" + b"\n".join(f"{i},r{i}".encode() for i in range(6)) + b"\n"
    monkeypatch.setattr(global_settings, "max_ingest_rows", 3)
    truncated = structured_tables.parse_file_tables(csv, "rows.csv")[0].dataframe
    assert len(truncated) == 3
    monkeypatch.setattr(global_settings, "max_ingest_rows", 10)
    full = structured_tables.parse_file_tables(csv, "rows.csv")[0].dataframe
    assert len(full) == 6


# --------------------------------------------------------------------------- #
# Iceberg round-trips past the native ceiling
# --------------------------------------------------------------------------- #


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


def test_iceberg_round_trips_beyond_native_ceiling(
    db_session: Session, project: Project, iceberg_catalog
):
    assert _SCALE_ROWS > structured_tables.MAX_ROWS  # exceeds the old wall

    dt = DataTable(
        project_id=project.id,
        display_name="scale",
        pg_table_name=f"data_{project.id.hex[:8]}_{uuid.uuid4().hex[:8]}",
        columns=_SCHEMA,
        row_count=0,
        storage_format=STORAGE_FORMAT_ICEBERG,
    )
    db_session.add(dt)
    db_session.commit()
    db_session.refresh(dt)

    df = pd.DataFrame({"id": range(_SCALE_ROWS), "label": ["x"] * _SCALE_ROWS})
    commit_snapshot(
        db_session, datatable_id=dt.id, df=df, schema_snapshot=_SCHEMA, idempotency_key="scale"
    )
    db_session.commit()
    db_session.refresh(dt)

    # Row count is tracked from the Iceberg snapshot summary.
    assert dt.row_count == _SCALE_ROWS

    # Full aggregate over all rows (streams through DuckDB, not held in Python).
    counted = query_datatable(db_session, dt, "SELECT count(*) AS n FROM dt")
    assert counted.rows[0]["n"] == _SCALE_ROWS

    # A filtered aggregate proves DuckDB sees every row.
    filtered = query_datatable(
        db_session, dt, "SELECT count(*) AS n FROM dt WHERE id >= ?", params=[_SCALE_ROWS - 10]
    )
    assert filtered.rows[0]["n"] == 10

    # A capped preview pushes the limit into the scan — only a handful of rows
    # materialise regardless of table size.
    preview = read_datatable_rows(db_session, dt, limit=5)
    assert len(preview.rows) == 5


def test_iceberg_live_append_batches_scale_to_large_stream(
    db_session: Session,
    project: Project,
    iceberg_catalog,
    session_factory,
    monkeypatch,
):
    monkeypatch.setattr(global_settings, "iceberg_enabled", True)
    monkeypatch.setattr(global_settings, "new_table_storage_format", "iceberg")
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="coinbase_market_data",
        display_name="Coinbase stress stream",
        credentials_encrypted="{}",
        config_json={},
    )
    db_session.add(connector)
    db_session.commit()
    db_session.refresh(connector)

    buffer = TabularAppendBuffer(
        session_factory=session_factory,
        connector=connector,
        display_name="Coinbase stress ticker",
        source_path="coinbase_market_data:stress_ticker",
        key_columns=["event_id"],
        flush_rows=10_000,
        flush_bytes=128 * 1024 * 1024,
        flush_seconds=999,
    )
    for index in range(_LIVE_APPEND_SCALE_ROWS):
        buffer.append(
            {
                "event_id": f"BTC-{index:06d}",
                "product_id": "BTC-USD",
                "price": 60_000.0 + (index / 100.0),
                "sequence_num": index,
            }
        )
    summary = buffer.summary()
    assert summary["rows"] == _LIVE_APPEND_SCALE_ROWS
    assert summary["batches"] == 10
    assert summary["flush_reasons"] == ["rows"] * 10

    db_session.expire_all()
    dt = db_session.get(DataTable, uuid.UUID(summary["id"]))
    assert dt is not None
    assert dt.storage_format == STORAGE_FORMAT_ICEBERG
    assert dt.row_count == _LIVE_APPEND_SCALE_ROWS

    counted = query_datatable(db_session, dt, "SELECT count(*) AS n FROM dt")
    assert counted.rows[0]["n"] == _LIVE_APPEND_SCALE_ROWS
    bounded = read_datatable_rows(db_session, dt, limit=7)
    assert len(bounded.rows) == 7

    health = inspect_iceberg_maintenance(
        dt,
        catalog=iceberg_catalog,
        data_file_count_threshold=10,
        snapshot_count_threshold=10,
    )
    assert health.data_file_count == 10
    assert health.snapshot_count == 10
    assert health.total_records == _LIVE_APPEND_SCALE_ROWS
    assert health.needs_attention is True
