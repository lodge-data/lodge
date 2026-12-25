"""Writer-layer tests for the Iceberg DataTable storage engine.

Covers the write seam routing: when a DataTable's ``storage_format ==
"iceberg"`` the three commit functions delegate to the Iceberg writer while
preserving the ledger/branch/stats/event contract, plus the writer-level
idempotency guard, the storage-format resolver, and that the native path is
untouched. Exercises a real Iceberg catalog (test Postgres + local-FS
warehouse) with the catalog monkeypatched into the commit path.
"""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from sqlalchemy import create_engine, text
from sqlmodel import Session, select

import backend.core.tables.iceberg as iceberg_pkg
from backend.config import Settings
from backend.config import settings as global_settings
from backend.core.connectors.sources.tabular_sync import TabularAppendBuffer, commit_tabular_table
from backend.core.tables.duckdb import read_datatable_arrow
from backend.core.tables.iceberg import get_catalog, table_identifier
from backend.core.tables.iceberg.maintenance import inspect_iceberg_maintenance
from backend.core.tables.iceberg.writer import (
    LODGE_IDEMPOTENCY_PROP,
    ensure_table,
    iceberg_append,
)
from backend.core.tables.ingestion.core import (
    create_table_from_dataframe,
    resolve_new_table_storage_format,
)
from backend.core.tables.transactions import commit_append, commit_snapshot
from backend.core.tables.transactions.upserts import commit_upsert
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import (
    STORAGE_FORMAT_ICEBERG,
    STORAGE_FORMAT_NATIVE,
    DataTable,
)
from backend.models.tables.files import DataTableFile
from backend.models.tables.transactions import DataTableTransaction

pytestmark = pytest.mark.integration

_CATALOG_SCHEMA = "iceberg_writer_test"


@pytest.fixture
def iceberg_catalog(database_url: str, tmp_path, monkeypatch, engine):
    """A real Iceberg catalog wired to the test Postgres + a local-FS warehouse,
    monkeypatched into the commit path so ``commit_iceberg`` uses it."""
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
    # commit_iceberg does `from backend.core.tables.iceberg import get_catalog`,
    # which re-reads the package attribute at call time.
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


def _iceberg_table(session: Session, dt: DataTable, catalog):
    return catalog.load_table(table_identifier(dt.project_id, dt.id, tenant_id=dt.tenant_id))


def _make_iceberg_datatable(session: Session, project: Project, *, name: str) -> DataTable:
    dt = DataTable(
        project_id=project.id,
        display_name=name,
        pg_table_name=f"data_{project.id.hex[:8]}_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "id", "type": "BIGINT"}, {"name": "label", "type": "TEXT"}],
        row_count=0,
        storage_format=STORAGE_FORMAT_ICEBERG,
    )
    session.add(dt)
    session.commit()
    session.refresh(dt)
    return dt


_SCHEMA = [{"name": "id", "type": "BIGINT"}, {"name": "label", "type": "TEXT"}]


# --------------------------------------------------------------------------- #
# storage-format resolver
# --------------------------------------------------------------------------- #


def test_resolve_storage_format_defaults_native(monkeypatch):
    monkeypatch.setattr(global_settings, "iceberg_enabled", False)
    monkeypatch.setattr(global_settings, "new_table_storage_format", "native")
    assert resolve_new_table_storage_format() == STORAGE_FORMAT_NATIVE


def test_resolve_storage_format_iceberg_only_when_enabled(monkeypatch):
    # Configured iceberg but engine disabled -> native (can't use a dead catalog).
    monkeypatch.setattr(global_settings, "iceberg_enabled", False)
    monkeypatch.setattr(global_settings, "new_table_storage_format", "iceberg")
    assert resolve_new_table_storage_format() == STORAGE_FORMAT_NATIVE
    # Enabled AND configured -> iceberg.
    monkeypatch.setattr(global_settings, "iceberg_enabled", True)
    assert resolve_new_table_storage_format() == STORAGE_FORMAT_ICEBERG


# --------------------------------------------------------------------------- #
# writer-level idempotency guard
# --------------------------------------------------------------------------- #


def test_writer_append_idempotency_guard(iceberg_catalog):
    import pyarrow as pa

    ident = (f"p_{uuid.uuid4().hex}", "dt_guard")
    iceberg_catalog.create_namespace_if_not_exists(ident[0])
    schema = pa.schema([pa.field("id", pa.int64())])
    table = ensure_table(iceberg_catalog, ident, schema)
    arrow = pa.table({"id": [1, 2]}, schema=schema)

    info1 = iceberg_append(table, arrow, idempotency_key="K1")
    # Same key again -> no second append; same snapshot, no duplicated rows.
    info2 = iceberg_append(table, arrow, idempotency_key="K1")
    assert info1.snapshot_id == info2.snapshot_id
    assert info2.total_records == 2
    reloaded = iceberg_catalog.load_table(ident)
    assert reloaded.scan().to_arrow().num_rows == 2
    # The snapshot carries the key.
    assert any((s.summary or {}).get(LODGE_IDEMPOTENCY_PROP) == "K1" for s in reloaded.snapshots())


# --------------------------------------------------------------------------- #
# commit routing: snapshot / append / upsert on an iceberg table
# --------------------------------------------------------------------------- #


def test_commit_snapshot_routes_to_iceberg(db_session: Session, project: Project, iceberg_catalog):
    dt = _make_iceberg_datatable(db_session, project, name="snap")
    df = pd.DataFrame({"id": [1, 2, 3], "label": ["a", "b", "c"]})

    result = commit_snapshot(
        db_session,
        datatable_id=dt.id,
        df=df,
        schema_snapshot=_SCHEMA,
        idempotency_key="snap-1",
    )
    db_session.commit()
    db_session.refresh(dt)

    # Ledger row is iceberg-shaped.
    tx = db_session.get(DataTableTransaction, result.transaction_id)
    assert tx is not None
    assert tx.iceberg_snapshot_id is not None
    assert tx.parquet_object_key.startswith("iceberg://")
    # Branch/live pointer advanced; row_count reflects the data.
    assert dt.live_transaction_id == tx.id
    assert dt.row_count == 3
    # No DataTableFile rows for iceberg tables (Iceberg owns file tracking).
    files = db_session.scalars(
        select(DataTableFile).where(DataTableFile.datatable_id == dt.id)
    ).all()
    assert files == []
    # Data really landed in Iceberg.
    scanned = _iceberg_table(db_session, dt, iceberg_catalog).scan().to_arrow()
    assert scanned.num_rows == 3
    assert sorted(scanned.to_pydict()["id"]) == [1, 2, 3]


def test_commit_append_routes_to_iceberg(db_session: Session, project: Project, iceberg_catalog):
    dt = _make_iceberg_datatable(db_session, project, name="app")
    commit_snapshot(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [1], "label": ["a"]}),
        schema_snapshot=_SCHEMA,
        idempotency_key="s",
    )
    db_session.commit()

    result = commit_append(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [2, 3], "label": ["b", "c"]}),
        schema_snapshot=_SCHEMA,
        idempotency_key="a",
    )
    db_session.commit()
    db_session.refresh(dt)

    assert dt.row_count == 3
    tx = db_session.get(DataTableTransaction, result.transaction_id)
    assert tx is not None
    assert tx.parquet_object_key.startswith("iceberg://")
    assert tx.delta_object_key is not None
    assert tx.delta_object_key.startswith(f"datatables/{project.id}/{dt.id}/transactions/")
    scanned = _iceberg_table(db_session, dt, iceberg_catalog).scan().to_arrow()
    assert scanned.num_rows == 3
    assert sorted(scanned.to_pydict()["id"]) == [1, 2, 3]


def test_commit_upsert_routes_to_iceberg(db_session: Session, project: Project, iceberg_catalog):
    dt = _make_iceberg_datatable(db_session, project, name="ups")
    commit_snapshot(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [1, 2], "label": ["a", "b"]}),
        schema_snapshot=_SCHEMA,
        idempotency_key="s",
    )
    db_session.commit()

    # id=2 updates, id=3 inserts.
    commit_upsert(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [2, 3], "label": ["B", "c"]}),
        schema_snapshot=_SCHEMA,
        idempotency_key="u",
        key_columns=["id"],
    )
    db_session.commit()
    db_session.refresh(dt)

    assert dt.row_count == 3
    out = _iceberg_table(db_session, dt, iceberg_catalog).scan().to_arrow().to_pydict()
    by_id = dict(zip(out["id"], out["label"]))
    assert by_id == {1: "a", 2: "B", 3: "c"}


def test_commit_snapshot_ledger_dedup(db_session: Session, project: Project, iceberg_catalog):
    dt = _make_iceberg_datatable(db_session, project, name="dedup")
    df = pd.DataFrame({"id": [1], "label": ["a"]})
    r1 = commit_snapshot(
        db_session, datatable_id=dt.id, df=df, schema_snapshot=_SCHEMA, idempotency_key="same"
    )
    db_session.commit()
    r2 = commit_snapshot(
        db_session, datatable_id=dt.id, df=df, schema_snapshot=_SCHEMA, idempotency_key="same"
    )
    db_session.commit()
    # Same logical commit -> same transaction, no second snapshot.
    assert r1.transaction_id == r2.transaction_id
    snaps = list(_iceberg_table(db_session, dt, iceberg_catalog).snapshots())
    assert len(snaps) == 1


def test_snapshot_recreates_on_schema_change(
    db_session: Session, project: Project, iceberg_catalog
):
    dt = _make_iceberg_datatable(db_session, project, name="evolve")
    commit_snapshot(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [1], "label": ["a"]}),
        schema_snapshot=_SCHEMA,
        idempotency_key="s1",
    )
    db_session.commit()
    # New snapshot with a different column set -> full replace (recreate).
    new_schema = [{"name": "id", "type": "BIGINT"}, {"name": "score", "type": "DOUBLE PRECISION"}]
    commit_snapshot(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [9], "score": [1.5]}),
        schema_snapshot=new_schema,
        idempotency_key="s2",
    )
    db_session.commit()
    scanned = _iceberg_table(db_session, dt, iceberg_catalog).scan().to_arrow()
    assert scanned.column_names == ["id", "score"]
    assert scanned.to_pydict()["id"] == [9]


@pytest.mark.parametrize("operation", ["upsert", "append"])
def test_a_new_column_widens_the_iceberg_table_and_keeps_earlier_rows(
    db_session: Session, project: Project, iceberg_catalog, operation: str
):
    """A live feed that gains a field adds a column; earlier rows read it as null."""

    dt = _make_iceberg_datatable(db_session, project, name=f"widen-{operation}")
    commit_snapshot(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [1, 2], "label": ["a", "b"]}),
        schema_snapshot=_SCHEMA,
        idempotency_key="s",
    )
    db_session.commit()
    widened = [*_SCHEMA, {"name": "received_at", "type": "TEXT"}]
    # Feeds widen the stored columns before writing (positional._reconcile_table_columns).
    dt.columns = widened
    db_session.add(dt)
    db_session.flush()
    frame = pd.DataFrame({"id": [3], "label": ["c"], "received_at": ["2026-10-16T12:00:00Z"]})
    if operation == "upsert":
        commit_upsert(
            db_session,
            datatable_id=dt.id,
            df=frame,
            schema_snapshot=widened,
            idempotency_key="u",
            key_columns=["id"],
        )
    else:
        commit_append(
            db_session,
            datatable_id=dt.id,
            df=frame,
            schema_snapshot=widened,
            idempotency_key="a",
        )
    db_session.commit()

    out = _iceberg_table(db_session, dt, iceberg_catalog).scan().to_arrow().to_pydict()
    by_id = dict(zip(out["id"], out["received_at"]))
    assert by_id == {1: None, 2: None, 3: "2026-10-16T12:00:00Z"}


def test_upsert_that_adds_a_column_updates_existing_keys(
    db_session: Session, project: Project, iceberg_catalog
):
    """Rows matched by key take the new column; the next upsert merges normally."""

    dt = _make_iceberg_datatable(db_session, project, name="widen-matched")
    commit_snapshot(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [1, 2], "label": ["a", "b"]}),
        schema_snapshot=_SCHEMA,
        idempotency_key="s",
    )
    db_session.commit()
    widened = [*_SCHEMA, {"name": "league", "type": "TEXT"}]
    for key, frame in (
        ("u1", pd.DataFrame({"id": [2, 3], "label": ["B", "c"], "league": ["m", "m"]})),
        ("u2", pd.DataFrame({"id": [3], "label": ["C"], "league": ["w"]})),
    ):
        # Called with the stored two-column schema, as a connector re-sync is:
        # the incoming column must still be kept.
        commit_upsert(
            db_session,
            datatable_id=dt.id,
            df=frame,
            schema_snapshot=widened,
            idempotency_key=key,
            key_columns=["id"],
        )
        db_session.commit()

    db_session.refresh(dt)
    assert [column["name"] for column in dt.columns] == ["id", "label", "league"]
    assert dt.row_count == 3
    out = _iceberg_table(db_session, dt, iceberg_catalog).scan().to_arrow().to_pylist()
    assert sorted((row["id"], row["label"], row["league"]) for row in out) == [
        (1, "a", None),
        (2, "B", "m"),
        (3, "C", "w"),
    ]
    # A retry of the widening upsert is a no-op, not a second delete + append.
    commit_upsert(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [2, 3], "label": ["B", "c"], "league": ["m", "m"]}),
        schema_snapshot=widened,
        idempotency_key="u1",
        key_columns=["id"],
    )
    db_session.commit()
    out = _iceberg_table(db_session, dt, iceberg_catalog).scan().to_arrow().to_pylist()
    assert sorted((row["id"], row["label"]) for row in out) == [(1, "a"), (2, "B"), (3, "C")]


# --------------------------------------------------------------------------- #
# native path is untouched
# --------------------------------------------------------------------------- #


def test_native_commit_unaffected(db_session: Session, project: Project):
    # No iceberg_catalog fixture -> engine disabled; a native table commits the
    # old way: a real parquet key + a DataTableFile row, no iceberg_snapshot_id.
    dt = DataTable(
        project_id=project.id,
        display_name="native",
        pg_table_name=f"data_{project.id.hex[:8]}_{uuid.uuid4().hex[:8]}",
        columns=_SCHEMA,
        row_count=0,
        storage_format=STORAGE_FORMAT_NATIVE,
    )
    db_session.add(dt)
    db_session.commit()
    db_session.refresh(dt)

    result = commit_snapshot(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [1, 2], "label": ["a", "b"]}),
        schema_snapshot=_SCHEMA,
        idempotency_key="n",
    )
    db_session.commit()

    tx = db_session.get(DataTableTransaction, result.transaction_id)
    assert tx.iceberg_snapshot_id is None
    assert tx.parquet_object_key.startswith(f"datatables/{project.id}/")
    files = db_session.scalars(
        select(DataTableFile).where(DataTableFile.datatable_id == dt.id)
    ).all()
    assert len(files) == 1


def test_create_table_from_dataframe_stamps_iceberg(
    db_session: Session, project: Project, iceberg_catalog, monkeypatch
):
    monkeypatch.setattr(global_settings, "iceberg_enabled", True)
    monkeypatch.setattr(global_settings, "new_table_storage_format", "iceberg")
    dt = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="from-df",
        df=pd.DataFrame({"id": [1, 2], "label": ["a", "b"]}),
        source_filename="from-df.csv",
    )
    db_session.refresh(dt)
    assert dt.storage_format == STORAGE_FORMAT_ICEBERG
    assert dt.live_transaction_id is not None
    # __row_id is injected by the orchestrator; the iceberg table has the data.
    scanned = _iceberg_table(db_session, dt, iceberg_catalog).scan().to_arrow()
    assert scanned.num_rows == 2


def test_create_table_from_dataframe_keeps_an_existing_native_table_native(
    db_session: Session,
    project: Project,
    iceberg_catalog,
    monkeypatch,
):
    """Turning Iceberg on applies to new tables only: re-ingesting an existing
    table writes through the engine that holds its earlier transactions."""
    monkeypatch.setattr(global_settings, "new_table_storage_format", "native")
    dt = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="stream-output",
        df=pd.DataFrame({"id": [1, 2], "label": ["a", "b"]}),
        source_filename="stream-output.json",
    )
    db_session.commit()
    first = dt.live_transaction_id
    assert dt.storage_format == STORAGE_FORMAT_NATIVE

    monkeypatch.setattr(global_settings, "iceberg_enabled", True)
    monkeypatch.setattr(global_settings, "new_table_storage_format", "iceberg")
    updated = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="stream-output",
        df=pd.DataFrame({"id": [3, 4], "label": ["c", "d"]}),
        source_filename="stream-output.json",
        target_datatable_id=dt.id,
    )

    db_session.refresh(updated)
    assert updated.id == dt.id
    assert updated.storage_format == STORAGE_FORMAT_NATIVE
    assert updated.live_transaction_id not in (None, first)
    assert sorted(read_datatable_arrow(db_session, updated).column("id").to_pylist()) == [3, 4]
    assert sorted(
        read_datatable_arrow(db_session, updated, transaction_id=first).column("id").to_pylist()
    ) == [1, 2]


def test_commit_tabular_table_preserves_existing_connector_storage_and_rows(
    db_session: Session,
    project: Project,
    iceberg_catalog,
    session_factory,
    monkeypatch,
):
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="live_quotes",
        display_name="Live quotes",
        credentials_encrypted="{}",
        config_json={},
    )
    db_session.add(connector)
    db_session.commit()
    db_session.refresh(connector)

    monkeypatch.setattr(global_settings, "iceberg_enabled", False)
    monkeypatch.setattr(global_settings, "new_table_storage_format", "native")
    existing = create_table_from_dataframe(
        session=db_session,
        project_id=project.id,
        display_name="Live quotes",
        df=pd.DataFrame({"event_id": ["BTC-1"], "price": [100.0]}),
        source_filename="live:quotes",
        connector_config_id=connector.id,
        source_path="live:quotes",
        physical_name_hint="Live quotes",
    )
    assert existing.storage_format == STORAGE_FORMAT_NATIVE
    assert existing.live_transaction_id is not None

    monkeypatch.setattr(global_settings, "iceberg_enabled", True)
    monkeypatch.setattr(global_settings, "new_table_storage_format", "iceberg")
    summary = commit_tabular_table(
        session_factory=session_factory,
        connector=connector,
        rows=[
            {"event_id": "BTC-2", "price": 101.0},
            {"event_id": "SOL-1", "price": 20.0},
        ],
        display_name="Live quotes",
        source_path="live:quotes",
        key_columns=["event_id"],
    )

    db_session.expire_all()
    preserved = db_session.get(DataTable, existing.id)
    assert preserved is not None
    assert summary["id"] == str(existing.id)
    assert summary["mode"] == "upsert"
    assert preserved.storage_format == STORAGE_FORMAT_NATIVE
    assert preserved.live_transaction_id is not None
    tables = db_session.exec(
        select(DataTable).where(
            DataTable.connector_config_id == connector.id,
            DataTable.source_path == "live:quotes",
        )
    ).all()
    assert [table.id for table in tables] == [existing.id]
    scanned = read_datatable_arrow(db_session, preserved)
    assert scanned.num_rows == 3
    assert set(scanned.column("event_id").to_pylist()) == {"BTC-1", "BTC-2", "SOL-1"}


def test_commit_tabular_table_append_mode_writes_iceberg_delta_and_dedupes_retry(
    db_session: Session,
    project: Project,
    iceberg_catalog,
    session_factory,
    monkeypatch,
):
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="coinbase_market_data",
        display_name="Coinbase live ticks",
        credentials_encrypted="{}",
        config_json={},
    )
    db_session.add(connector)
    db_session.commit()
    db_session.refresh(connector)

    monkeypatch.setattr(global_settings, "iceberg_enabled", True)
    monkeypatch.setattr(global_settings, "new_table_storage_format", "iceberg")
    first = commit_tabular_table(
        session_factory=session_factory,
        connector=connector,
        rows=[{"event_id": "BTC-1", "product_id": "BTC-USD", "price": 100.0}],
        display_name="Coinbase ticker",
        source_path="coinbase_market_data:ticker",
        key_columns=["event_id"],
        write_mode="append",
    )
    second = commit_tabular_table(
        session_factory=session_factory,
        connector=connector,
        rows=[
            {"event_id": "BTC-2", "product_id": "BTC-USD", "price": 101.0},
            {"event_id": "SOL-1", "product_id": "SOL-USD", "price": 20.0},
        ],
        display_name="Coinbase ticker",
        source_path="coinbase_market_data:ticker",
        key_columns=["event_id"],
        write_mode="append",
    )
    retry = commit_tabular_table(
        session_factory=session_factory,
        connector=connector,
        rows=[
            {"event_id": "BTC-2", "product_id": "BTC-USD", "price": 101.0},
            {"event_id": "SOL-1", "product_id": "SOL-USD", "price": 20.0},
        ],
        display_name="Coinbase ticker",
        source_path="coinbase_market_data:ticker",
        key_columns=["event_id"],
        write_mode="append",
    )

    assert first["mode"] == "snapshot"
    assert second["mode"] == "append"
    assert retry["mode"] == "append"
    assert retry["id"] == second["id"] == first["id"]

    db_session.expire_all()
    table = db_session.get(DataTable, uuid.UUID(first["id"]))
    assert table is not None
    assert table.storage_format == STORAGE_FORMAT_ICEBERG
    assert table.row_count == 3
    transactions = db_session.scalars(
        select(DataTableTransaction)
        .where(DataTableTransaction.datatable_id == table.id)
        .order_by(DataTableTransaction.committed_at)
    ).all()
    assert [tx.transaction_type for tx in transactions] == ["snapshot", "append"]
    assert transactions[1].delta_object_key is not None

    scanned = _iceberg_table(db_session, table, iceberg_catalog).scan().to_arrow()
    assert scanned.num_rows == 3
    assert sorted(scanned.to_pydict()["event_id"]) == ["BTC-1", "BTC-2", "SOL-1"]


def test_tabular_append_buffer_flushes_large_live_stream_to_iceberg_in_chunks(
    db_session: Session,
    project: Project,
    iceberg_catalog,
    session_factory,
    monkeypatch,
):
    if project.tenant_id is None:
        project.tenant_id = uuid.uuid4()
        db_session.add(project)
        db_session.commit()
        db_session.refresh(project)

    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="coinbase_market_data",
        display_name="Coinbase live ticks",
        credentials_encrypted="{}",
        config_json={},
    )
    db_session.add(connector)
    db_session.commit()
    db_session.refresh(connector)

    monkeypatch.setattr(global_settings, "iceberg_enabled", True)
    monkeypatch.setattr(global_settings, "new_table_storage_format", "iceberg")
    buffer = TabularAppendBuffer(
        session_factory=session_factory,
        connector=connector,
        display_name="Coinbase ticker",
        source_path="coinbase_market_data:ticker",
        key_columns=["event_id"],
        flush_rows=5_000,
    )

    for index in range(12_000):
        buffer.append(
            {
                "event_id": f"BTC-{index:05d}",
                "product_id": "BTC-USD",
                "price": 100.0 + (index / 1000.0),
                "sequence": index,
            }
        )
    summary = buffer.summary()

    assert summary["rows"] == 12_000
    assert summary["mode"] == "append"
    assert summary["batches"] == 3
    assert summary["flush_reasons"] == ["rows", "rows", "finalize"]

    db_session.expire_all()
    table = db_session.get(DataTable, uuid.UUID(summary["id"]))
    assert table is not None
    assert table.storage_format == STORAGE_FORMAT_ICEBERG
    assert table.row_count == 12_000
    transactions = db_session.scalars(
        select(DataTableTransaction)
        .where(DataTableTransaction.datatable_id == table.id)
        .order_by(DataTableTransaction.committed_at)
    ).all()
    assert [tx.transaction_type for tx in transactions] == ["snapshot", "append", "append"]
    assert [tx.row_count for tx in transactions] == [5_000, 5_000, 2_000]

    retry = commit_tabular_table(
        session_factory=session_factory,
        connector=connector,
        rows=[
            {
                "event_id": f"BTC-{index:05d}",
                "product_id": "BTC-USD",
                "price": 100.0 + (index / 1000.0),
                "sequence": index,
            }
            for index in range(10_000, 12_000)
        ],
        display_name="Coinbase ticker",
        source_path="coinbase_market_data:ticker",
        key_columns=["event_id"],
        write_mode="append",
    )
    assert retry["mode"] == "append"

    db_session.expire_all()
    table = db_session.get(DataTable, table.id)
    assert table is not None
    assert table.row_count == 12_000
    transactions_after_retry = db_session.scalars(
        select(DataTableTransaction).where(DataTableTransaction.datatable_id == table.id)
    ).all()
    assert len(transactions_after_retry) == 3

    scanned = _iceberg_table(db_session, table, iceberg_catalog).scan().to_arrow()
    assert scanned.num_rows == 12_000
    event_ids = sorted(scanned.to_pydict()["event_id"])
    assert event_ids[0] == "BTC-00000"
    assert event_ids[-1] == "BTC-11999"

    health = inspect_iceberg_maintenance(
        table,
        catalog=iceberg_catalog,
        data_file_count_threshold=3,
        snapshot_count_threshold=3,
    )
    assert health.data_file_count == 3
    assert health.snapshot_count == 3
    assert health.total_records == 12_000
    assert health.needs_attention is True
    assert health.needs_data_file_compaction is True
    assert health.needs_snapshot_retention is True


def test_tabular_append_buffer_flushes_by_bytes_and_time(
    db_session: Session,
    project: Project,
    iceberg_catalog,
    session_factory,
    monkeypatch,
):
    connector = ConnectorConfig(
        project_id=project.id,
        tenant_id=project.tenant_id,
        connector_type="coinbase_market_data",
        display_name="Coinbase live ticks",
        credentials_encrypted="{}",
        config_json={},
    )
    db_session.add(connector)
    db_session.commit()
    db_session.refresh(connector)

    monkeypatch.setattr(global_settings, "iceberg_enabled", True)
    monkeypatch.setattr(global_settings, "new_table_storage_format", "iceberg")
    now = 1000.0

    def monotonic() -> float:
        return now

    byte_buffer = TabularAppendBuffer(
        session_factory=session_factory,
        connector=connector,
        display_name="Coinbase byte ticker",
        source_path="coinbase_market_data:byte_ticker",
        key_columns=["event_id"],
        flush_rows=100,
        flush_bytes=180,
        flush_seconds=999,
        monotonic=monotonic,
    )
    byte_buffer.append({"event_id": "byte-1", "payload": "x" * 90})
    byte_buffer.append({"event_id": "byte-2", "payload": "x" * 90})
    byte_summary = byte_buffer.summary()
    assert byte_summary["rows"] == 2
    assert byte_summary["batches"] == 1
    assert byte_summary["flush_reasons"] == ["bytes"]

    time_buffer = TabularAppendBuffer(
        session_factory=session_factory,
        connector=connector,
        display_name="Coinbase time ticker",
        source_path="coinbase_market_data:time_ticker",
        key_columns=["event_id"],
        flush_rows=100,
        flush_bytes=10_000,
        flush_seconds=5,
        monotonic=monotonic,
    )
    time_buffer.append({"event_id": "time-1", "payload": "a"})
    now += 6
    time_buffer.append({"event_id": "time-2", "payload": "b"})
    time_summary = time_buffer.summary()
    assert time_summary["rows"] == 2
    assert time_summary["batches"] == 1
    assert time_summary["flush_reasons"] == ["time"]
