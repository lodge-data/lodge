"""Re-upserting the same keys keeps the recorded row count equal to the rows a read returns.

A delete file must name each removed row once: the table's row count is data rows minus
delete rows. Each re-upsert of the same keys used to mark every earlier, already-deleted copy
of those rows again, so the recorded count dropped by one per stale copy while reads stayed
right. A model run pinned to such a transaction was then refused at staging ("exported 782
rows; the admitted snapshot has 488").
"""

from __future__ import annotations

import pandas as pd
import pytest
from sqlmodel import Session, select

from backend.core.tables.duckdb import write_datatable_parquet
from backend.core.tables.transactions import commit_snapshot, commit_upsert
from backend.models.projects.projects import Project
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


def _rows_at(db_session: Session, dt, transaction_id, tmp_path) -> int:  # None reads HEAD
    return write_datatable_parquet(
        db_session, dt, tmp_path / f"{transaction_id}.parquet", transaction_id=transaction_id
    ).rows


def test_repeated_upserts_of_the_same_keys_keep_the_count_exact(
    db_session: Session, project: Project, tmp_path
) -> None:
    dt = _table(db_session, project, "redelete")
    commit_snapshot(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [1, 2, 3], "x": [1, 2, 3]}),
        schema_snapshot=SCHEMA,
        idempotency_key="base",
    )
    # A second game's rows arrive, then are re-synced twice (same keys each time).
    for n in range(3):
        commit_upsert(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"id": [4, 5], "x": [40 + n, 50 + n]}),
            schema_snapshot=SCHEMA,
            idempotency_key=f"resync-{n}",
        )
    db_session.commit()

    txs = db_session.exec(
        select(DataTableTransaction)
        .where(DataTableTransaction.datatable_id == dt.id)
        .order_by(DataTableTransaction.committed_at)
    ).all()
    assert [t.effective_row_count for t in txs] == [3, 5, 5, 5]
    for t in txs:
        assert _rows_at(db_session, dt, t.id, tmp_path) == t.effective_row_count


def test_an_upsert_that_also_adds_rows_counts_only_live_replacements(
    db_session: Session, project: Project, tmp_path
) -> None:
    dt = _table(db_session, project, "redelete_mix")
    commit_snapshot(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [1, 2], "x": [1, 2]}),
        schema_snapshot=SCHEMA,
        idempotency_key="base",
    )
    commit_upsert(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [2], "x": [20]}),
        schema_snapshot=SCHEMA,
        idempotency_key="u1",
    )
    last = commit_upsert(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [2, 3], "x": [200, 30]}),
        schema_snapshot=SCHEMA,
        idempotency_key="u2",
    )
    db_session.commit()
    tx = db_session.get(DataTableTransaction, last.transaction_id)
    assert tx.effective_row_count == 3
    assert _rows_at(db_session, dt, tx.id, tmp_path) == 3


def test_the_repair_restores_counts_written_before_the_fix(
    db_session: Session, project: Project, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from backend.core.tables.transactions import count_repair, upserts

    dt = _table(db_session, project, "redelete_repair")
    commit_snapshot(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": [1, 2, 3], "x": [1, 2, 3]}),
        schema_snapshot=SCHEMA,
        idempotency_key="base",
    )
    # Reproduce the pre-fix writer: the delete scan does not see earlier deletes.
    with monkeypatch.context() as m:
        m.setattr(upserts, "_active_delete_files", lambda *a, **k: [])
        for n in range(3):
            commit_upsert(
                db_session,
                datatable_id=dt.id,
                df=pd.DataFrame({"id": [4, 5], "x": [40 + n, 50 + n]}),
                schema_snapshot=SCHEMA,
                idempotency_key=f"old-resync-{n}",
            )
    db_session.commit()
    rows_before = _rows_at(db_session, dt, None, tmp_path)
    assert rows_before == 5

    assert (dt.id, None) in count_repair.candidate_tables(db_session)
    repair = count_repair.plan_table(db_session, dt.id, None)
    assert repair is not None
    # Like prod: the first re-sync is exact, the next names the stale copy again.
    assert repair.head_recorded == 3 and repair.head_true == 5
    assert [(r, c) for _, r, c in repair.transactions] == [(3, 5)]

    written = count_repair.apply_table(db_session, repair)
    db_session.commit()
    assert written["head_recorded_after"] == written["head_true_after"] == 5
    assert written["transactions_corrected"] == 1
    assert _rows_at(db_session, dt, None, tmp_path) == rows_before
    assert count_repair.plan_table(db_session, dt.id, None) is None
