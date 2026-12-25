"""Focused coverage for the public DataTable transaction facade."""

from __future__ import annotations

import pandas as pd
import pytest
from sqlmodel import Session, col, select

import backend.core.tables.transactions as transactions
import backend.core.tables.transactions.commits as transaction_commits
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.files import CONTENT_DATA, DataTableFile, DataTableStats
from backend.models.tables.transactions import (
    TRANSACTION_TYPE_APPEND,
    DataTableTransaction,
)

pytestmark = pytest.mark.integration


def _make_datatable(project: Project, suffix: str) -> DataTable:
    return DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name=f"facade_{suffix}",
        pg_table_name=f"data_{project.id.hex[:8]}_facade_{suffix}",
        columns=[{"name": "x", "type": "BIGINT"}],
        row_count=0,
        source_filename=f"{suffix}.csv",
        status="active",
    )


def test_commit_append_facade_updates_files_stats_and_event(
    db_session: Session,
    project: Project,
) -> None:
    dt = _make_datatable(project, "append")
    db_session.add(dt)
    db_session.commit()

    schema = [{"name": "x", "type": "BIGINT"}]
    result = transactions.commit_append(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"x": [1, 2]}),
        schema_snapshot=schema,
        idempotency_key="append-1",
    )
    db_session.commit()

    tx = db_session.get(DataTableTransaction, result.transaction_id)
    assert tx is not None
    assert tx.transaction_type == TRANSACTION_TYPE_APPEND
    assert result.row_count == 2

    db_session.refresh(dt)
    assert dt.live_transaction_id == tx.id
    assert dt.row_count == 2

    stats = db_session.get(DataTableStats, dt.id)
    assert stats is not None
    assert stats.record_count == 2
    assert stats.next_row_id == 2
    assert stats.active_file_count == 1

    files = db_session.scalars(
        select(DataTableFile).where(DataTableFile.datatable_id == dt.id)
    ).all()
    assert len(files) == 1
    assert files[0].content == CONTENT_DATA
    assert files[0].row_count == 2
    assert files[0].row_id_start == 0

    event = db_session.scalars(
        select(DomainEvent).where(
            DomainEvent.verb == "datatable.materialized",
            DomainEvent.asset_id == dt.id,
        )
    ).one()
    assert event.payload["transaction_id"] == str(tx.id)
    assert event.payload["transaction_type"] == TRANSACTION_TYPE_APPEND
    assert event.payload["row_count"] == 2


def test_should_compact_facade_threshold_edges() -> None:
    assert (
        transactions.should_compact(
            active_data_files=0,
            active_delete_files=0,
            deleted_rows=100,
            live_rows=100,
        )
        is False
    )


def test_commit_append_can_defer_compaction(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    dt = _make_datatable(project, "defer_compaction")
    db_session.add(dt)
    db_session.commit()
    enqueued: list[object] = []
    monkeypatch.setattr(
        transaction_commits,
        "_maybe_enqueue_compaction",
        lambda **kwargs: enqueued.append(kwargs),
    )

    transactions.commit_append(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"x": [1]}),
        schema_snapshot=[{"name": "x", "type": "BIGINT"}],
        idempotency_key="deferred-append",
        enqueue_compaction=False,
    )
    db_session.commit()

    assert enqueued == []
    assert (
        transactions.should_compact(
            active_data_files=32,
            active_delete_files=0,
            deleted_rows=0,
            live_rows=100,
        )
        is True
    )
    assert (
        transactions.should_compact(
            active_data_files=1,
            active_delete_files=1,
            deleted_rows=30,
            live_rows=70,
        )
        is True
    )


def test_compact_datatable_facade_rewrites_active_files(
    db_session: Session,
    project: Project,
) -> None:
    dt = _make_datatable(project, "compact")
    db_session.add(dt)
    db_session.commit()

    schema = [{"name": "x", "type": "BIGINT"}]
    transactions.commit_snapshot(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"x": [1]}),
        schema_snapshot=schema,
        idempotency_key="compact-seed",
    )
    db_session.commit()
    transactions.commit_append(
        db_session,
        datatable_id=dt.id,
        df=pd.DataFrame({"x": [2]}),
        schema_snapshot=schema,
        idempotency_key="compact-append",
    )
    db_session.commit()

    before = db_session.scalars(
        select(DataTableFile).where(
            DataTableFile.datatable_id == dt.id,
            col(DataTableFile.end_transaction_id).is_(None),
        )
    ).all()
    assert len(before) == 2

    result = transactions.compact_datatable(db_session, datatable_id=dt.id)
    db_session.commit()

    assert result.transaction_id is not None
    assert result.files_compacted == 2
    assert result.rows_in_snapshot == 2
    assert result.skipped_reason is None

    db_session.refresh(dt)
    assert dt.live_transaction_id == result.transaction_id

    active = db_session.scalars(
        select(DataTableFile).where(
            DataTableFile.datatable_id == dt.id,
            col(DataTableFile.end_transaction_id).is_(None),
        )
    ).all()
    assert len(active) == 1
    assert active[0].begin_transaction_id == result.transaction_id
    assert active[0].row_count == 2

    stats = db_session.get(DataTableStats, dt.id)
    assert stats is not None
    assert stats.record_count == 2
    assert stats.active_file_count == 1
