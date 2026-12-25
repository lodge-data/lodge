from __future__ import annotations

import uuid

import pandas as pd
import pytest
from sqlmodel import Session, select

from backend.core.tables.transactions import (
    TransactionCommitError,
    commit_snapshot,
    commit_upsert,
    read_transaction_rows,
)
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.models.tables.files import DataTableStats
from backend.models.tables.transactions import (
    TRANSACTION_TYPE_SNAPSHOT,
    TRANSACTION_TYPE_UPSERT,
    DataTableTransaction,
)
from backend.tests.api.tabular.table_transaction_test_helpers import make_datatable

pytestmark = pytest.mark.integration


class TestCommitSnapshot:
    def test_writes_parquet_and_row(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = make_datatable(project, "writes")
        db_session.add(dt)
        db_session.commit()

        df = pd.DataFrame({"x": [1, 2, 3]})
        result = commit_snapshot(
            db_session,
            datatable_id=dt.id,
            df=df,
            schema_snapshot=[{"name": "x", "type": "BIGINT"}],
            idempotency_key="seed-1",
            message="first commit",
        )
        db_session.commit()

        # Transaction row exists, points at parquet, links back to dt.
        tx = db_session.get(DataTableTransaction, result.transaction_id)
        assert tx is not None
        assert tx.datatable_id == dt.id
        assert tx.transaction_type == TRANSACTION_TYPE_SNAPSHOT
        assert tx.row_count == 3
        assert tx.parent_transaction_id is None
        assert tx.parquet_object_key.startswith(f"datatables/{project.id}/{dt.id}/transactions/")

        # DataTable now points at the new transaction.
        db_session.refresh(dt)
        assert dt.live_transaction_id == tx.id

        # Parquet blob is round-trippable via the read primitive.
        df_back = read_transaction_rows(db_session, tx.id)
        assert list(df_back["x"]) == [1, 2, 3]

    def test_second_commit_threads_parent(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = make_datatable(project, "parent")
        db_session.add(dt)
        db_session.commit()

        first = commit_snapshot(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"x": [1]}),
            schema_snapshot=[{"name": "x", "type": "BIGINT"}],
            idempotency_key="key-1",
        )
        db_session.commit()

        second = commit_snapshot(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"x": [2, 3]}),
            schema_snapshot=[{"name": "x", "type": "BIGINT"}],
            idempotency_key="key-2",
        )
        db_session.commit()

        tx2 = db_session.get(DataTableTransaction, second.transaction_id)
        assert tx2 is not None
        assert tx2.parent_transaction_id == first.transaction_id

        db_session.refresh(dt)
        assert dt.live_transaction_id == second.transaction_id

    def test_same_idempotency_key_short_circuits(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = make_datatable(project, "idem")
        db_session.add(dt)
        db_session.commit()

        first = commit_snapshot(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"x": [1, 2]}),
            schema_snapshot=[{"name": "x", "type": "BIGINT"}],
            idempotency_key="same",
        )
        db_session.commit()

        # Second call with the same idempotency_key returns the
        # existing transaction — no new row, no second parquet write.
        again = commit_snapshot(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"x": [99]}),  # different df, must be ignored
            schema_snapshot=[{"name": "x", "type": "BIGINT"}],
            idempotency_key="same",
        )
        db_session.commit()

        assert again.transaction_id == first.transaction_id
        # Only one transaction row for this DataTable.
        rows = db_session.scalars(
            select(DataTableTransaction).where(DataTableTransaction.datatable_id == dt.id)
        ).all()
        assert len(rows) == 1


class TestCommitEvents:
    def test_snapshot_commit_emits_datatable_materialized(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = make_datatable(project, "event_snapshot")
        db_session.add(dt)
        db_session.commit()

        result = commit_snapshot(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"x": [1, 2]}),
            schema_snapshot=[{"name": "x", "type": "BIGINT"}],
            idempotency_key="event-snapshot",
        )
        db_session.commit()

        event = db_session.scalars(
            select(DomainEvent).where(
                DomainEvent.verb == "datatable.materialized",
                DomainEvent.asset_id == dt.id,
            )
        ).one()
        assert event.project_id == project.id
        assert event.tenant_id == project.tenant_id
        assert event.payload["transaction_id"] == str(result.transaction_id)
        assert event.payload["transaction_type"] == TRANSACTION_TYPE_SNAPSHOT
        assert event.payload["row_count"] == 2

    def test_upsert_commit_emits_datatable_materialized_for_latest_transaction(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = make_datatable(project, "event_upsert")
        dt.columns = [
            {"name": "id", "type": "BIGINT"},
            {"name": "value", "type": "BIGINT"},
        ]
        dt.pk_columns = ["id"]
        db_session.add(dt)
        db_session.commit()

        commit_snapshot(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"id": [1, 2], "value": [10, 20]}),
            schema_snapshot=dt.columns,
            idempotency_key="upsert-seed",
        )
        db_session.commit()

        result = commit_upsert(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"id": [2, 3], "value": [25, 30]}),
            schema_snapshot=dt.columns,
            idempotency_key="upsert-event",
            key_columns=["id"],
        )
        db_session.commit()

        db_session.refresh(dt)
        assert dt.live_transaction_id == result.transaction_id

        events = db_session.scalars(
            select(DomainEvent)
            .where(
                DomainEvent.verb == "datatable.materialized",
                DomainEvent.asset_id == dt.id,
            )
            .order_by(DomainEvent.emitted_at)
        ).all()
        assert len(events) == 2
        latest = events[-1]
        assert latest.payload["transaction_id"] == str(result.transaction_id)
        assert latest.payload["transaction_type"] == TRANSACTION_TYPE_UPSERT
        assert latest.payload["row_count"] == 3

    def test_upsert_honors_cancellation_before_writing(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = make_datatable(project, "cancelled_upsert")
        dt.columns = [{"name": "id", "type": "BIGINT"}]
        dt.pk_columns = ["id"]
        db_session.add(dt)
        db_session.commit()

        def cancelled() -> None:
            raise RuntimeError("cancelled by test")

        with pytest.raises(RuntimeError, match="cancelled by test"):
            commit_upsert(
                db_session,
                datatable_id=dt.id,
                df=pd.DataFrame({"id": [1]}),
                schema_snapshot=dt.columns,
                idempotency_key="cancel-before-write",
                cancellation_check=cancelled,
            )

        db_session.refresh(dt)
        assert dt.live_transaction_id is None

    def test_upsert_reconciles_corrupt_stats_row_before_publishing_count(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = make_datatable(project, "upsert_reconciles_stats")
        dt.columns = [
            {"name": "id", "type": "BIGINT"},
            {"name": "value", "type": "BIGINT"},
        ]
        dt.pk_columns = ["id"]
        db_session.add(dt)
        db_session.commit()

        commit_snapshot(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"id": [1, 2], "value": [10, 20]}),
            schema_snapshot=dt.columns,
            idempotency_key="reconcile-seed",
        )
        stats = db_session.get(DataTableStats, dt.id)
        assert stats is not None
        stats.record_count = -600
        db_session.add(stats)
        db_session.commit()

        result = commit_upsert(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"id": [2, 3], "value": [25, 30]}),
            schema_snapshot=dt.columns,
            idempotency_key="reconcile-upsert",
            key_columns=["id"],
        )
        db_session.commit()

        db_session.refresh(dt)
        assert dt.live_transaction_id == result.transaction_id
        assert dt.row_count == 3

        latest = db_session.scalars(
            select(DomainEvent)
            .where(
                DomainEvent.verb == "datatable.materialized",
                DomainEvent.asset_id == dt.id,
            )
            .order_by(DomainEvent.emitted_at.desc())
        ).first()
        assert latest is not None
        assert latest.payload["transaction_id"] == str(result.transaction_id)
        assert latest.payload["row_count"] == 3

    def test_upsert_snapshot_recovery_replaces_missing_active_files(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from backend.core.tables.duckdb import BlobUnavailableError

        dt = make_datatable(project, "missing_file_recovery")
        dt.columns = [
            {"name": "id", "type": "BIGINT"},
            {"name": "value", "type": "BIGINT"},
        ]
        dt.pk_columns = ["id"]
        db_session.add(dt)
        db_session.commit()

        commit_snapshot(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"id": [1, 2], "value": [10, 20]}),
            schema_snapshot=dt.columns,
            idempotency_key="recovery-seed",
        )
        db_session.commit()

        def _missing_files(*args, **kwargs):
            raise BlobUnavailableError("active parquet object missing")

        monkeypatch.setattr(
            "backend.core.tables.transactions.upserts._compute_delete_positions",
            _missing_files,
        )

        result = commit_upsert(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"id": [2, 3], "value": [25, 30]}),
            schema_snapshot=dt.columns,
            idempotency_key="recovery-upsert",
            key_columns=["id"],
            snapshot_on_missing_files=True,
        )
        db_session.commit()

        tx = db_session.get(DataTableTransaction, result.transaction_id)
        assert tx is not None
        assert tx.transaction_type == TRANSACTION_TYPE_SNAPSHOT

        db_session.refresh(dt)
        assert dt.live_transaction_id == tx.id
        assert dt.row_count == 2
        recovered = read_transaction_rows(db_session, tx.id).sort_values("id")
        assert recovered[["id", "value"]].to_dict("records") == [
            {"id": 2, "value": 25},
            {"id": 3, "value": 30},
        ]

    def test_upsert_missing_active_files_raises_by_default(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from backend.core.tables.duckdb import BlobUnavailableError

        dt = make_datatable(project, "missing_file_strict")
        dt.columns = [{"name": "id", "type": "BIGINT"}]
        dt.pk_columns = ["id"]
        db_session.add(dt)
        db_session.commit()

        commit_snapshot(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"id": [1]}),
            schema_snapshot=dt.columns,
            idempotency_key="strict-seed",
        )
        db_session.commit()

        def _missing_files(*args, **kwargs):
            raise BlobUnavailableError("active parquet object missing")

        monkeypatch.setattr(
            "backend.core.tables.transactions.upserts._compute_delete_positions",
            _missing_files,
        )

        with pytest.raises(BlobUnavailableError):
            commit_upsert(
                db_session,
                datatable_id=dt.id,
                df=pd.DataFrame({"id": [2]}),
                schema_snapshot=dt.columns,
                idempotency_key="strict-upsert",
                key_columns=["id"],
            )

    def test_idempotent_retry_does_not_emit_duplicate_event(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        dt = make_datatable(project, "event_idem")
        db_session.add(dt)
        db_session.commit()

        first = commit_snapshot(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"x": [1]}),
            schema_snapshot=[{"name": "x", "type": "BIGINT"}],
            idempotency_key="event-idem",
        )
        db_session.commit()

        again = commit_snapshot(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"x": [99]}),
            schema_snapshot=[{"name": "x", "type": "BIGINT"}],
            idempotency_key="event-idem",
        )
        db_session.commit()

        assert again.transaction_id == first.transaction_id
        events = db_session.scalars(
            select(DomainEvent).where(
                DomainEvent.verb == "datatable.materialized",
                DomainEvent.asset_id == dt.id,
            )
        ).all()
        assert len(events) == 1


class TestCommitSnapshotErrors:
    def test_unknown_datatable_raises(
        self,
        db_session: Session,
    ) -> None:
        with pytest.raises(TransactionCommitError):
            commit_snapshot(
                db_session,
                datatable_id=uuid.uuid4(),
                df=pd.DataFrame({"x": [1]}),
                schema_snapshot=[{"name": "x", "type": "BIGINT"}],
                idempotency_key="ghost",
            )

    def test_read_unknown_transaction_raises(
        self,
        db_session: Session,
    ) -> None:
        with pytest.raises(TransactionCommitError):
            read_transaction_rows(db_session, uuid.uuid4())


class TestUpsertKeyIndexCache:
    def test_repeat_upserts_decode_each_active_file_once(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """Streaming syncs commit one upsert per batch; each active file's
        key columns must be decoded from blob storage once per process, not
        once per batch (an O(N^2) blob scan)."""
        from backend.core.tables.storage import parquet as parquet_storage
        from backend.core.tables.transactions.upsert_key_cache import (
            file_key_index_cache,
        )

        file_key_index_cache.clear()
        decoded_keys: list[str] = []
        real_read = parquet_storage.read_parquet_blob_as_arrow

        def counting_read(object_key: str, *args, **kwargs):
            decoded_keys.append(object_key)
            return real_read(object_key, *args, **kwargs)

        monkeypatch.setattr(parquet_storage, "read_parquet_blob_as_arrow", counting_read)

        dt = make_datatable(project, "key_cache")
        dt.columns = [
            {"name": "id", "type": "BIGINT"},
            {"name": "value", "type": "BIGINT"},
        ]
        dt.pk_columns = ["id"]
        db_session.add(dt)
        db_session.commit()

        commit_snapshot(
            db_session,
            datatable_id=dt.id,
            df=pd.DataFrame({"id": [1, 2, 3], "value": [10, 20, 30]}),
            schema_snapshot=dt.columns,
            idempotency_key="cache-seed",
        )
        db_session.commit()

        for batch in range(3):
            commit_upsert(
                db_session,
                datatable_id=dt.id,
                df=pd.DataFrame({"id": [batch + 2], "value": [100 + batch]}),
                schema_snapshot=dt.columns,
                idempotency_key=f"cache-batch-{batch}",
                key_columns=["id"],
            )
            db_session.commit()

        # Snapshot file plus the first two upsert files get decoded — each
        # exactly once, even though every later commit re-scans the whole
        # active set (the third upsert's own file is never a prior file).
        assert len(decoded_keys) == len(set(decoded_keys))
        # Deleted row positions live in files of their own; only data files hold keys.
        data_files = [key for key in decoded_keys if not key.endswith("-deletes.parquet")]
        assert len(data_files) == 3

        from backend.core.tables.transactions.common import _active_logical_row_count

        # Seed rows 1-3, upserts touched 2, 3, 4: two masked, one new.
        assert _active_logical_row_count(db_session, datatable_id=dt.id) == 4
