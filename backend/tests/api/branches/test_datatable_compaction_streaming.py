"""Streaming, group-wise DataTable compaction.

The old compaction read the whole table into memory, so on a large table the
worker was OOM-killed on every retry.
These tests pin the properties that fix that: every merge call sees a bounded
group, the output file count follows from the bound, a crash between groups
leaves a readable table the next run finishes, and delete vectors that span
groups keep the table exact throughout.
"""

from __future__ import annotations

import random
import uuid

import pandas as pd
import pytest
from sqlmodel import Session, col, select

from backend.core.tables.duckdb import query_datatable, read_datatable_arrow
from backend.core.tables.transactions import (
    commit_append,
    commit_snapshot,
    commit_upsert,
    compact_datatable,
    compaction_groups,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import CONTENT_DATA, CONTENT_DELETE, DataTableFile, DataTableStats
from backend.tests.api.tabular.table_transaction_test_helpers import make_datatable

pytestmark = pytest.mark.integration

SCHEMA = [{"name": "x", "type": "BIGINT"}]
KEYED_SCHEMA = [{"name": "id", "type": "BIGINT"}, {"name": "value", "type": "BIGINT"}]


def _active_files(session: Session, dt: DataTable, content: str | None = None):
    stmt = (
        select(DataTableFile)
        .where(
            DataTableFile.datatable_id == dt.id,
            col(DataTableFile.end_transaction_id).is_(None),
        )
        .order_by(col(DataTableFile.file_order))
    )
    if content is not None:
        stmt = stmt.where(DataTableFile.content == content)
    return session.scalars(stmt).all()


def _appended_table(session: Session, project: Project, suffix: str, *, files: int, rows: int):
    dt = make_datatable(project, suffix)
    session.add(dt)
    session.commit()
    for index in range(files):
        commit_append(
            session,
            datatable_id=dt.id,
            df=pd.DataFrame({"x": range(index * rows, (index + 1) * rows)}),
            schema_snapshot=SCHEMA,
            idempotency_key=f"append-{suffix}-{index}",
            enqueue_compaction=False,
        )
        session.commit()
    return dt


def _record_merges(monkeypatch, *, fail_on_call: int | None = None) -> list[tuple[int, int]]:
    """Wrap the streaming merge to record (files, live rows) per group."""
    real = compaction_groups.merge_data_files_to_parquet
    seen: list[tuple[int, int]] = []

    def wrapped(data_files, delete_positions, dest, **kwargs):
        live = sum(f.row_count - len(delete_positions.get(f.id, ())) for f in data_files)
        seen.append((len(data_files), live))
        if fail_on_call is not None and len(seen) == fail_on_call:
            raise RuntimeError("worker killed between groups")
        return real(data_files, delete_positions, dest, **kwargs)

    monkeypatch.setattr(compaction_groups, "merge_data_files_to_parquet", wrapped)
    return seen


def test_groups_are_bounded_and_output_file_count_follows(
    db_session: Session, project: Project, monkeypatch
) -> None:
    dt = _appended_table(db_session, project, "grp", files=12, rows=100)
    seen = _record_merges(monkeypatch)

    result = compact_datatable(
        db_session, datatable_id=dt.id, max_group_rows=350, max_group_bytes=1 << 40
    )

    # 12 x 100 rows under a 350-row bound: three files per group, four groups.
    assert seen == [(3, 300)] * 4
    assert all(live <= 350 for _files, live in seen)
    assert result.skipped_reason is None
    assert result.files_compacted == 12
    assert result.rows_in_snapshot == 1200

    active = _active_files(db_session, dt, CONTENT_DATA)
    assert [f.row_count for f in active] == [300, 300, 300, 300]
    assert [f.file_order for f in active] == [0, 1, 2, 3]
    assert all(f.size_bytes > 0 for f in active)
    stats = db_session.get(DataTableStats, dt.id)
    assert stats is not None
    assert (stats.record_count, stats.active_file_count) == (1200, 4)
    db_session.refresh(dt)
    assert dt.live_transaction_id == result.transaction_id
    assert dt.row_count == 1200
    # Row order survives because groups are contiguous runs in read order.
    assert read_datatable_arrow(db_session, dt)["x"].to_pylist() == list(range(1200))

    # Merged files are sealed, so a second run has nothing to rewrite.
    again = compact_datatable(
        db_session, datatable_id=dt.id, max_group_rows=350, max_group_bytes=1 << 40
    )
    assert again.skipped_reason == "already compact"
    assert len(_active_files(db_session, dt, CONTENT_DATA)) == 4


def test_crash_between_groups_leaves_readable_table_next_run_finishes(
    db_session: Session, project: Project, monkeypatch
) -> None:
    dt = _appended_table(db_session, project, "crash", files=12, rows=100)
    with monkeypatch.context() as merge_patch:
        _record_merges(merge_patch, fail_on_call=2)
        with pytest.raises(RuntimeError, match="worker killed"):
            compact_datatable(
                db_session, datatable_id=dt.id, max_group_rows=350, max_group_bytes=1 << 40
            )
    db_session.rollback()

    # The first group committed; the in-flight group left no trace.
    active = _active_files(db_session, dt, CONTENT_DATA)
    assert [f.row_count for f in active] == [300] + [100] * 9
    assert [f.file_order for f in active] == list(range(10))
    assert read_datatable_arrow(db_session, dt)["x"].to_pylist() == list(range(1200))
    stats = db_session.get(DataTableStats, dt.id)
    assert stats is not None
    assert (stats.record_count, stats.active_file_count) == (1200, 10)

    result = compact_datatable(
        db_session, datatable_id=dt.id, max_group_rows=350, max_group_bytes=1 << 40
    )
    assert result.files_compacted == 9
    assert [f.row_count for f in _active_files(db_session, dt, CONTENT_DATA)] == [300] * 4
    assert read_datatable_arrow(db_session, dt)["x"].to_pylist() == list(range(1200))


def test_delete_vectors_spanning_groups_keep_table_exact(
    db_session: Session, project: Project, monkeypatch
) -> None:
    dt = make_datatable(project, "deletes")
    dt.columns = KEYED_SCHEMA
    dt.pk_columns = ["id"]
    db_session.add(dt)
    db_session.commit()

    rng = random.Random(7)
    reference: dict[int, int] = {i: rng.randrange(1_000) for i in range(200)}
    commit_snapshot(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"id": list(reference), "value": list(reference.values())}),
        schema_snapshot=KEYED_SCHEMA,
        idempotency_key="seed",
    )
    db_session.commit()
    next_id = 200
    for batch in range(6):
        ids = rng.sample(sorted(reference), 20) + list(range(next_id, next_id + 20))
        next_id += 20
        values = [rng.randrange(1_000) for _ in ids]
        commit_upsert(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"id": ids, "value": values}),
            schema_snapshot=KEYED_SCHEMA,
            idempotency_key=f"upsert-{batch}",
            key_columns=["id"],
        )
        db_session.commit()
        reference.update(zip(ids, values))
    assert len(_active_files(db_session, dt, CONTENT_DELETE)) == 6

    def assert_exact_and_consistent() -> None:
        rows = query_datatable(db_session, dt, "select id, value from dt").rows
        assert {row["id"]: row["value"] for row in rows} == reference
        assert len(rows) == len(reference)
        data_ids = {f.id for f in _active_files(db_session, dt, CONTENT_DATA)}
        for delete_file in _active_files(db_session, dt, CONTENT_DELETE):
            targets = {uuid.UUID(k) for k in delete_file.metadata_json["deleted_files"]}
            assert targets <= data_ids, "active delete vector references a closed file"
        stats = db_session.get(DataTableStats, dt.id)
        assert stats is not None
        assert stats.record_count == len(reference)

    with monkeypatch.context() as merge_patch:
        _record_merges(merge_patch, fail_on_call=2)
        with pytest.raises(RuntimeError, match="worker killed"):
            compact_datatable(
                db_session, datatable_id=dt.id, max_group_rows=100, max_group_bytes=1 << 40
            )
    db_session.rollback()
    # The seed file was rewritten alone (it carried deletes); the six vectors
    # that targeted it collapsed into at most one holding still-live targets.
    assert len(_active_files(db_session, dt, CONTENT_DELETE)) <= 1
    assert_exact_and_consistent()

    result = compact_datatable(
        db_session, datatable_id=dt.id, max_group_rows=100, max_group_bytes=1 << 40
    )
    assert result.skipped_reason is None
    assert _active_files(db_session, dt, CONTENT_DELETE) == []
    assert_exact_and_consistent()
    assert all(f.row_count <= 100 for f in _active_files(db_session, dt, CONTENT_DATA)[1:])
