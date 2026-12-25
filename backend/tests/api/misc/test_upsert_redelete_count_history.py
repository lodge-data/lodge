"""The repair's one-pass history count matches a from-scratch recount at every transaction.

``historical_true_counts`` replaced a per-transaction ``true_row_count`` that listed every
file row and re-read every live delete blob for each transaction. On a table
with tens of thousands of transactions that does not finish in a useful time. These tests hold
the sweep to the recount (and to what a read returns) across appends, overlapping pre-fix
upserts, compaction that closes delete files, and a full snapshot, and show that its cost does
not grow with the number of transactions.
"""

from __future__ import annotations

import pandas as pd
import pytest
from sqlalchemy import event
from sqlmodel import Session, col, select

from backend.core.tables.duckdb import write_datatable_parquet
from backend.core.tables.transactions import (
    commit_append,
    commit_snapshot,
    commit_upsert,
    compact_datatable,
)
from backend.models.projects.projects import Project
from backend.models.tables.files import CONTENT_DELETE, DataTableFile
from backend.models.tables.transactions import DataTableTransaction
from backend.tests.api.tabular.table_transaction_test_helpers import make_datatable

pytestmark = pytest.mark.integration

SCHEMA = [{"name": "id", "type": "BIGINT"}, {"name": "x", "type": "BIGINT"}]


def _table(db_session: Session, project: Project, suffix: str):
    dt = make_datatable(project, suffix)
    dt.columns = SCHEMA
    dt.pk_columns = ["id"]
    db_session.add(dt)
    db_session.commit()
    return dt


def _transactions(db_session: Session, dt) -> list[DataTableTransaction]:
    return list(
        db_session.exec(
            select(DataTableTransaction)
            .where(DataTableTransaction.datatable_id == dt.id)
            .order_by(col(DataTableTransaction.committed_at), col(DataTableTransaction.id))
        ).all()
    )


def _pre_fix_upserts(db_session: Session, dt, monkeypatch, keys: list[int], times: int, tag: str):
    """Upserts as the pre-fix writer made them: deletes name earlier-deleted rows again."""
    from backend.core.tables.transactions import upserts

    with monkeypatch.context() as m:
        m.setattr(upserts, "_active_delete_files", lambda *a, **k: [])
        for n in range(times):
            commit_upsert(
                db_session,
                datatable_id=dt.id,
                df=pd.DataFrame({"id": keys, "x": [k * 10 + n for k in keys]}),
                schema_snapshot=SCHEMA,
                idempotency_key=f"{tag}-{n}",
            )


def test_sweep_matches_a_recount_and_a_read_at_every_transaction(
    db_session: Session, project: Project, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.core.tables.transactions import count_repair

    dt = _table(db_session, project, "history_sweep")
    commit_snapshot(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [1, 2, 3], "x": [1, 2, 3]}),
        schema_snapshot=SCHEMA,
        idempotency_key="base",
    )
    commit_append(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [4, 5], "x": [4, 5]}),
        schema_snapshot=SCHEMA,
        idempotency_key="append",
        enqueue_compaction=False,
    )
    _pre_fix_upserts(db_session, dt, monkeypatch, [4, 5, 6], 3, "old")
    db_session.commit()
    # Compaction closes every delete file and rewrites their data files.
    compact_datatable(db_session, datatable_id=dt.id)
    db_session.commit()
    _pre_fix_upserts(db_session, dt, monkeypatch, [2, 6], 2, "after-compact")
    commit_upsert(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [2, 7], "x": [200, 70]}),
        schema_snapshot=SCHEMA,
        idempotency_key="fixed-upsert",
    )
    commit_snapshot(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [9, 10], "x": [9, 10]}),
        schema_snapshot=SCHEMA,
        idempotency_key="overwrite",
    )
    _pre_fix_upserts(db_session, dt, monkeypatch, [10], 2, "after-overwrite")
    db_session.commit()

    txs = _transactions(db_session, dt)
    closed_deletes = db_session.exec(
        select(DataTableFile).where(
            DataTableFile.datatable_id == dt.id,
            DataTableFile.content == CONTENT_DELETE,
            col(DataTableFile.end_transaction_id).is_not(None),
        )
    ).all()
    assert closed_deletes, "the history must include delete files that were closed"

    swept = count_repair.historical_true_counts(db_session, dt, txs)

    recounted = {tx.id: count_repair.true_row_count(db_session, dt, tx.id) for tx in txs}
    assert swept == recounted
    for tx in txs:
        rows = write_datatable_parquet(
            db_session, dt, tmp_path / f"{tx.id}.parquet", transaction_id=tx.id
        ).rows
        assert swept[tx.id] == rows


def test_sweep_reads_each_delete_blob_once_and_issues_constant_queries(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.core.tables.transactions import count_repair

    dt = _table(db_session, project, "history_scale")
    commit_snapshot(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": list(range(20)), "x": list(range(20))}),
        schema_snapshot=SCHEMA,
        idempotency_key="base",
    )
    upserts = 40
    _pre_fix_upserts(db_session, dt, monkeypatch, [1, 2, 3], upserts, "resync")
    db_session.commit()
    txs = _transactions(db_session, dt)
    assert len(txs) == upserts + 1

    blob_reads: list[object] = []
    real_load = count_repair._load_delete_positions

    def counting_load(files):
        blob_reads.extend(f.id for f in files)
        return real_load(files)

    monkeypatch.setattr(count_repair, "_load_delete_positions", counting_load)
    statements: list[str] = []

    def record(conn, cursor, statement, *args):
        statements.append(statement)

    engine = db_session.get_bind()
    event.listen(engine, "before_cursor_execute", record)
    try:
        swept = count_repair.historical_true_counts(db_session, dt, txs)
    finally:
        event.remove(engine, "before_cursor_execute", record)

    delete_ids = set(
        db_session.exec(
            select(DataTableFile.id).where(
                DataTableFile.datatable_id == dt.id, DataTableFile.content == CONTENT_DELETE
            )
        ).all()
    )
    assert len(delete_ids) == upserts
    # One blob read per delete file, not one per (transaction, live delete file).
    assert sorted(map(str, blob_reads)) == sorted(map(str, delete_ids))
    # Two file listings, whatever the transaction count; blob reads touch no SQL.
    assert len(statements) <= 2
    # Every re-sync replaces three live rows: the table holds 20 rows throughout.
    assert set(swept.values()) == {20}


def test_closing_a_delete_file_restores_only_the_rows_no_live_delete_still_removes() -> None:
    import uuid

    import numpy as np

    from backend.core.tables.transactions import count_repair

    data_a, data_b = uuid.uuid4(), uuid.uuid4()
    d1, d2 = uuid.uuid4(), uuid.uuid4()
    sweep = count_repair._LiveCountSweep()

    sweep.open_data(data_a, 10)
    sweep.open_data(data_b, 4)
    sweep.open_delete(d1, {data_a: np.array([1, 2]), data_b: np.array([0])})
    sweep.open_delete(d2, {data_a: np.array([2, 3])})
    # a: 10 - |{1, 2, 3}|, b: 4 - |{0}|
    assert sweep.count() == 7 + 3
    # Position 2 is still removed by d2; positions 1 and b's 0 come back.
    sweep.close_delete(d1)
    assert sweep.count() == 8 + 4
    sweep.close_delete(d2)
    assert sweep.count() == 10 + 4
    sweep.close_data(data_a)
    assert sweep.count() == 4
