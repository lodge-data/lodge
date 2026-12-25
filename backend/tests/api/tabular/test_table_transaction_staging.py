"""Connector table commits keep object-storage I/O out of the database transaction.

Sept 2 2026: http_dataset syncs died with "SSL connection has been closed
unexpectedly" because ``commit_upsert`` decoded every active file's key
columns and uploaded parquet while its transaction (and the per-table
advisory lock) was open; PostgreSQL's idle-in-transaction timeout killed the
backend before the branch-head SELECT. These tests pin the staged design:
blobs are written first with no transaction open, and a stage bound to a
moved active-file set is refused rather than committed.
"""

from __future__ import annotations

import uuid
from types import SimpleNamespace
from typing import Any, Callable

import pandas as pd
import pytest
from sqlmodel import Session, select

import backend.core.tables.storage.parquet as parquet_storage
import backend.core.tables.transactions.commits as commits_module
import backend.core.tables.transactions.staging as staging_module
import backend.core.tables.transactions.upserts as upserts_module
from backend.core.connectors.sources.tabular_sync import commit_tabular_table
from backend.core.tables.duckdb import query_datatable
from backend.core.tables.transactions import commit_append, commit_snapshot, commit_upsert
from backend.core.tables.transactions.staging import (
    StagedWriteStale,
    resolve_commit_target,
    stage_parquet,
    stage_upsert,
)
from backend.core.tables.transactions.upsert_key_cache import file_key_index_cache
from backend.models.connectors.configs import ConnectorConfig
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction
from backend.tests.api.tabular.table_transaction_test_helpers import make_datatable

pytestmark = pytest.mark.integration

SCHEMA = [{"name": "id", "type": "BIGINT"}, {"name": "value", "type": "BIGINT"}]
SOURCE_PATH = "http_dataset:records"


class _TrackingFactory:
    """Real sessions on the test connection, tracked so I/O can prove it ran idle."""

    def __init__(self, db_session: Session) -> None:
        self._connection = db_session.connection()
        self.live: list[Session] = []

    def __call__(self) -> Session:
        session = Session(bind=self._connection, join_transaction_mode="create_savepoint")
        self.live.append(session)
        return session

    def open_transactions(self) -> int:
        return sum(1 for session in self.live if session.in_transaction())


def _seed_connector_table(
    db_session: Session, project: Project
) -> tuple[ConnectorConfig, DataTable]:
    connector = ConnectorConfig(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="http_dataset",
        display_name="Records",
        credentials_encrypted="",
        status="active",
        config_json={},
    )
    dt = make_datatable(project, "staged")
    dt.columns = SCHEMA
    dt.pk_columns = ["id"]
    dt.connector_config_id = connector.id
    dt.source_path = SOURCE_PATH
    db_session.add(connector)
    db_session.add(dt)
    db_session.commit()
    commit_snapshot(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [1, 2, 3], "value": [10, 20, 30]}),
        schema_snapshot=SCHEMA,
        idempotency_key="seed",
    )
    db_session.commit()
    return connector, dt


def _rows(db_session: Session, dt: DataTable) -> list[tuple[int, int]]:
    db_session.expire_all()
    result = query_datatable(db_session, dt, "select id, value from dt order by id")
    return [(int(row["id"]), int(row["value"])) for row in result.rows]


def _commit_batch(
    factory: Callable[[], Session],
    connector: ConnectorConfig,
    rows: list[dict[str, Any]],
    lodge_columns: frozenset[str] = frozenset(),
) -> dict[str, Any]:
    return commit_tabular_table(
        session_factory=factory,
        connector=SimpleNamespace(
            id=connector.id,
            project_id=connector.project_id,
            tenant_id=connector.tenant_id,
        ),
        rows=rows,
        display_name="Records",
        source_path=SOURCE_PATH,
        key_columns=["id"],
        idempotency_scope="sync-1",
        enqueue_compaction=False,
        lodge_columns=lodge_columns,
    )


def test_connector_batches_do_storage_io_with_no_transaction_open(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector, dt = _seed_connector_table(db_session, project)
    factory = _TrackingFactory(db_session)
    file_key_index_cache.clear()
    storage_calls: list[str] = []

    def _guarded(name: str, real: Callable[..., Any]) -> Callable[..., Any]:
        def wrapped(*args: Any, **kwargs: Any) -> Any:
            assert factory.open_transactions() == 0, f"{name} ran inside a transaction"
            storage_calls.append(name)
            return real(*args, **kwargs)

        return wrapped

    monkeypatch.setattr(
        staging_module, "write_parquet_blob", _guarded("data", parquet_storage.write_parquet_blob)
    )
    monkeypatch.setattr(
        upserts_module,
        "write_parquet_blob",
        _guarded("deletes", parquet_storage.write_parquet_blob),
    )
    monkeypatch.setattr(
        parquet_storage,
        "read_parquet_blob_as_arrow",
        _guarded("keys", parquet_storage.read_parquet_blob_as_arrow),
    )

    summary = _commit_batch(factory, connector, [{"id": 2, "value": 25}, {"id": 4, "value": 40}])

    assert summary["mode"] == "upsert"
    assert summary["id"] == str(dt.id)
    assert storage_calls == ["data", "keys", "deletes"]
    assert factory.open_transactions() == 0
    assert _rows(db_session, dt) == [(1, 10), (2, 25), (3, 30), (4, 40)]


def test_replayed_batch_skips_staging_entirely(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector, dt = _seed_connector_table(db_session, project)
    factory = _TrackingFactory(db_session)
    batch = [{"id": 2, "value": 25}]
    _commit_batch(factory, connector, batch)
    tx_count = db_session.query(DataTableTransaction).filter_by(datatable_id=dt.id).count()

    def _refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("a replayed batch must not write blobs")

    monkeypatch.setattr(staging_module, "write_parquet_blob", _refuse)
    _commit_batch(factory, connector, batch)

    assert db_session.query(DataTableTransaction).filter_by(datatable_id=dt.id).count() == tx_count
    assert _rows(db_session, dt) == [(1, 10), (2, 25), (3, 30)]


def test_stage_bound_to_moved_active_files_is_refused_then_restaged(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector, dt = _seed_connector_table(db_session, project)
    factory = _TrackingFactory(db_session)
    target = resolve_commit_target(factory, datatable_id=dt.id, action="upsert rows into it")
    df = pd.DataFrame({"id": [2], "value": [25]})
    stale = stage_upsert(factory, target=target, df=df, key_columns=["id"])

    # Another writer lands between staging and the locked commit.
    commit_upsert(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [3], "value": [35]}),
        schema_snapshot=SCHEMA,
        idempotency_key="concurrent",
    )
    db_session.commit()

    with pytest.raises(StagedWriteStale):
        commit_upsert(
            db_session,
            datatable_id=dt.id,
            df=df,
            schema_snapshot=SCHEMA,
            idempotency_key="stale",
            staged=stale,
        )
    db_session.rollback()

    # The connector helper re-stages against the fresh file set and lands.
    real_stage = staging_module.stage_upsert
    stages: list[Any] = []

    def racing_stage(*args: Any, **kwargs: Any) -> Any:
        staged = real_stage(*args, **kwargs)
        stages.append(staged)
        if len(stages) == 1:
            commit_upsert(
                db_session,
                datatable_id=dt.id,
                df=pd.DataFrame({"id": [1], "value": [11]}),
                schema_snapshot=SCHEMA,
                idempotency_key="racer",
            )
            db_session.commit()
        return staged

    monkeypatch.setattr(staging_module, "stage_upsert", racing_stage)
    _commit_batch(factory, connector, [{"id": 2, "value": 26}])

    assert len(stages) == 2
    assert stages[0].parquet == stages[1].parquet
    assert _rows(db_session, dt) == [(1, 11), (2, 26), (3, 35)]


def test_staged_append_commits_the_staged_blob_without_rewriting_it(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    connector, dt = _seed_connector_table(db_session, project)
    del connector
    factory = _TrackingFactory(db_session)
    target = resolve_commit_target(factory, datatable_id=dt.id, action="append rows to it")
    staged = stage_parquet(pd.DataFrame({"id": [4], "value": [40]}), target)

    def _refuse(*args: Any, **kwargs: Any) -> None:
        raise AssertionError("a staged commit must not write parquet")

    monkeypatch.setattr(commits_module, "write_parquet_blob", _refuse)
    committed = commit_append(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [4], "value": [40]}),
        schema_snapshot=SCHEMA,
        idempotency_key="append-staged",
        staged=staged,
    )
    db_session.commit()

    assert committed.transaction_id == staged.transaction_id
    assert committed.parquet_object_key == staged.parquet_object_key
    assert _rows(db_session, dt) == [(1, 10), (2, 20), (3, 30), (4, 40)]

    other = make_datatable(project, "other")
    db_session.add(other)
    db_session.commit()
    with pytest.raises(StagedWriteStale):
        commit_append(
            db_session,
            datatable_id=other.id,
            df=pd.DataFrame({"id": [5], "value": [50]}),
            schema_snapshot=SCHEMA,
            idempotency_key="wrong-table",
            staged=staged,
        )


def test_connector_resync_of_the_same_rows_keeps_the_count_exact(
    db_session: Session,
    project: Project,
) -> None:
    # The ESPN plays connector re-syncs a game by upserting the same keys; every
    # re-sync used to re-delete the stale copies and the recorded count fell.
    connector, dt = _seed_connector_table(db_session, project)
    factory = _TrackingFactory(db_session)
    for value in (25, 26, 27):
        _commit_batch(factory, connector, [{"id": 2, "value": value}, {"id": 9, "value": value}])
    db_session.expire_all()
    head = (
        db_session.query(DataTableTransaction)
        .filter_by(datatable_id=dt.id)
        .order_by(DataTableTransaction.committed_at.desc())
        .first()
    )
    rows = _rows(db_session, dt)
    assert rows == [(1, 10), (2, 27), (3, 30), (9, 27)]
    assert head is not None and head.effective_row_count == len(rows)


def test_resync_adds_csv_positions_to_a_table_synced_without_them(
    db_session: Session,
    project: Project,
) -> None:
    """A dataset first synced before rows carried positions gets them on the
    next sync: the upsert stores the internal column for every row it writes."""
    from backend.core.tables.ingestion.column_schema import INTERNAL_SHEET_POSITION_COLUMN
    from backend.core.tables.storage.tiered_read import read_rows

    connector, dt = _seed_connector_table(db_session, project)
    file_key_index_cache.clear()
    positions = {key: f'{{"row":{key + 1},"col":1,"file":"data.csv"}}' for key in (1, 2, 3)}

    _commit_batch(
        _TrackingFactory(db_session),
        connector,
        [
            {"id": key, "value": key * 10, INTERNAL_SHEET_POSITION_COLUMN: position}
            for key, position in positions.items()
        ],
        lodge_columns=frozenset({INTERNAL_SHEET_POSITION_COLUMN}),
    )

    db_session.expire_all()
    table = db_session.get(DataTable, dt.id)
    assert table is not None
    stored = {
        int(row["id"]): row.get(INTERNAL_SHEET_POSITION_COLUMN)
        for row in read_rows(db_session, table, include_internal_columns=True).rows
    }
    assert stored == positions
    # Lodge's own column, not a user column renamed by name sanitizing.
    assert "lodge_sheet_position" not in [column["name"] for column in table.columns or []]
    assert _rows(db_session, dt) == [(1, 10), (2, 20), (3, 30)]


def test_a_resync_gives_every_row_an_id_a_python_transform_reads(
    db_session: Session,
    project: Project,
    tmp_path,
) -> None:
    """A re-sync that adds a column to existing rows writes them with row ids:
    transforms name their source rows by id, and a missing one drops the row
    out of every trail built on it."""
    from types import SimpleNamespace as Entry

    import pyarrow.parquet as pq

    from backend.core.tables.ingestion.column_schema import (
        INTERNAL_ROW_ID_COLUMN,
        INTERNAL_SHEET_POSITION_COLUMN,
    )
    from backend.core.tables.storage.tiered_read import read_rows
    from backend.core.transforms.runners.stage_inputs import stage_inputs_to_tmpdir

    connector = ConnectorConfig(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="http_dataset",
        display_name="Records",
        credentials_encrypted="",
        status="active",
        config_json={},
    )
    db_session.add(connector)
    db_session.commit()
    file_key_index_cache.clear()
    # The first sync creates the table, as it did for the live datasets.
    created = _commit_batch(
        _TrackingFactory(db_session),
        connector,
        [{"id": key, "value": key * 10} for key in (1, 2, 3)],
    )
    db_session.expire_all()
    table = db_session.exec(
        select(DataTable).where(DataTable.connector_config_id == connector.id)
    ).one()
    assert created
    before = {
        int(row["id"]): row[INTERNAL_ROW_ID_COLUMN]
        for row in read_rows(db_session, table, include_internal_columns=True).rows
    }
    assert all(isinstance(value, str) and value for value in before.values())

    file_key_index_cache.clear()
    _commit_batch(
        _TrackingFactory(db_session),
        connector,
        [
            {"id": key, "value": key * 10, INTERNAL_SHEET_POSITION_COLUMN: f'{{"row":{key + 1}}}'}
            for key in (1, 2, 3)
        ],
        lodge_columns=frozenset({INTERNAL_SHEET_POSITION_COLUMN}),
    )

    db_session.expire_all()
    table = db_session.get(DataTable, table.id)
    assert table is not None
    after = {
        int(row["id"]): row.get(INTERNAL_ROW_ID_COLUMN)
        for row in read_rows(db_session, table, include_internal_columns=True).rows
    }
    assert all(isinstance(value, str) and value for value in after.values()), after

    staged = stage_inputs_to_tmpdir(
        db_session,
        [Entry(name="records", datatable=table, dataframe=None)],
        tmp_path,
        row_cap=1000,
        too_large_message="too large",
        error_cls=RuntimeError,
    )
    frame = pq.read_table(tmp_path / "in_records.parquet").to_pandas()
    assert INTERNAL_ROW_ID_COLUMN in frame.columns, list(frame.columns)
    assert all(isinstance(value, str) and value for value in frame[INTERNAL_ROW_ID_COLUMN])
    assert staged.rows == 3


def test_appended_and_upserted_rows_get_row_ids_and_keep_ones_already_set(
    db_session: Session,
    project: Project,
) -> None:
    """Writers that commit directly, not through a staged sync, also give
    every new row of a table that declares row ids an id, and an id a caller
    set is the one stored."""
    from backend.core.tables.ingestion.column_schema import INTERNAL_ROW_ID_COLUMN
    from backend.core.tables.storage.tiered_read import read_rows

    _connector, dt = _seed_connector_table(db_session, project)
    # Tables ingestion creates declare the column.
    dt.columns = [*SCHEMA, {"name": INTERNAL_ROW_ID_COLUMN, "type": "TEXT"}]
    db_session.add(dt)
    db_session.commit()
    commit_append(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [4], "value": [40], INTERNAL_ROW_ID_COLUMN: ["kept-4"]}),
        schema_snapshot=SCHEMA,
        idempotency_key="append-ids",
    )
    db_session.commit()
    file_key_index_cache.clear()
    commit_upsert(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [2, 5], "value": [21, 50]}),
        schema_snapshot=SCHEMA,
        key_columns=["id"],
        idempotency_key="upsert-ids",
    )
    db_session.commit()

    db_session.expire_all()
    table = db_session.get(DataTable, dt.id)
    assert table is not None
    ids = {
        int(row["id"]): row.get(INTERNAL_ROW_ID_COLUMN)
        for row in read_rows(db_session, table, include_internal_columns=True).rows
    }
    assert ids[4] == "kept-4"
    for key in (2, 5):
        assert isinstance(ids[key], str) and ids[key]
    assert ids[2] != ids[5]
    head = (
        db_session.query(DataTableTransaction)
        .filter_by(datatable_id=dt.id)
        .order_by(DataTableTransaction.committed_at.desc())
        .first()
    )
    assert head is not None
    assert INTERNAL_ROW_ID_COLUMN in [column["name"] for column in head.schema_snapshot]


def test_a_source_column_spelled_like_a_lodge_column_stays_user_data(
    db_session: Session,
    project: Project,
) -> None:
    """Only columns the connector declares keep Lodge's reserved names. A
    source that sends ``__row_id`` or an access tuple cannot set a row's
    identity or who may read it."""
    from backend.core.tables.ingestion.column_schema import (
        INTERNAL_ACCESS_TUPLE_COLUMN,
        INTERNAL_ROW_ID_COLUMN,
    )
    from backend.core.tables.storage.tiered_read import read_rows

    connector, dt = _seed_connector_table(db_session, project)
    # Tables ingestion creates declare the column, so a spoofed id would compete.
    dt.columns = [*SCHEMA, {"name": INTERNAL_ROW_ID_COLUMN, "type": "TEXT"}]
    db_session.add(dt)
    db_session.commit()
    file_key_index_cache.clear()
    _commit_batch(
        _TrackingFactory(db_session),
        connector,
        [
            {
                "id": 1,
                "value": 11,
                INTERNAL_ROW_ID_COLUMN: "spoofed",
                INTERNAL_ACCESS_TUPLE_COLUMN: "spoofed",
            }
        ],
    )

    db_session.expire_all()
    table = db_session.get(DataTable, dt.id)
    assert table is not None
    row = next(
        row
        for row in read_rows(db_session, table, include_internal_columns=True).rows
        if int(row["id"]) == 1
    )
    assert row[INTERNAL_ROW_ID_COLUMN] != "spoofed"
    assert row.get(INTERNAL_ACCESS_TUPLE_COLUMN) != "spoofed"
    assert row["row_id"] == "spoofed"
    assert row["lodge_access_tuple"] == "spoofed"


def test_a_connector_table_that_lost_its_row_id_declaration_gets_ids_back(
    db_session: Session,
    project: Project,
) -> None:
    """A sync written before syncs carried ids replaced the table's declared
    columns with its own schema, which had no ``__row_id``. The next sync
    still gives every row an id and declares the column again."""
    from backend.core.tables.ingestion.column_schema import (
        INTERNAL_ROW_ID_COLUMN,
        declares_row_ids,
    )
    from backend.core.tables.storage.tiered_read import read_rows

    connector, dt = _seed_connector_table(db_session, project)
    assert not declares_row_ids(dt.columns)
    file_key_index_cache.clear()
    _commit_batch(
        _TrackingFactory(db_session),
        connector,
        [{"id": key, "value": key * 11} for key in (1, 2, 3)],
    )

    db_session.expire_all()
    table = db_session.get(DataTable, dt.id)
    assert table is not None
    assert declares_row_ids(table.columns)
    ids = [
        row[INTERNAL_ROW_ID_COLUMN]
        for row in read_rows(db_session, table, include_internal_columns=True).rows
    ]
    assert len(ids) == 3
    assert all(isinstance(value, str) and value for value in ids)
    assert len(set(ids)) == 3


def test_a_table_without_declared_row_ids_is_written_as_before(
    db_session: Session,
    project: Project,
) -> None:
    """A table no connector feeds gets ``__row_id`` only if it declares it; no
    write adds the column to a table whose schema never had it."""
    from backend.core.tables.ingestion.column_schema import INTERNAL_ROW_ID_COLUMN

    _connector, dt = _seed_connector_table(db_session, project)
    dt.connector_config_id = None
    db_session.add(dt)
    db_session.commit()
    file_key_index_cache.clear()
    commit_upsert(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [2], "value": [22]}),
        schema_snapshot=SCHEMA,
        key_columns=["id"],
        idempotency_key="upsert-undeclared",
    )
    db_session.commit()

    head = (
        db_session.query(DataTableTransaction)
        .filter_by(datatable_id=dt.id)
        .order_by(DataTableTransaction.committed_at.desc())
        .first()
    )
    assert head is not None
    assert INTERNAL_ROW_ID_COLUMN not in [column["name"] for column in head.schema_snapshot]
    assert _rows(db_session, dt) == [(1, 10), (2, 22), (3, 30)]
