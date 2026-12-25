"""Real PostgreSQL lineage and real Parquet change-reader contracts."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
from sqlalchemy import text

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.tables.storage.parquet import ParquetIOError
from backend.core.tables.transactions.changes import (
    FullSnapshotRequired,
    open_transaction_changes,
)
from backend.models.base import utcnow
from backend.models.project_branches import ProjectBranch
from backend.models.tables.files import DataTableFile
from backend.models.tables.transactions import DataTableTransaction
from backend.tests.api.tabular.table_transaction_test_helpers import make_datatable


@pytest.fixture
def ledger(db_session, project, tmp_path, monkeypatch):
    table = make_datatable(project, "changes")
    table.columns = []
    db_session.add(table)
    db_session.flush()
    blobs = {}
    opened = []

    def download(key, destination):
        opened.append(key)
        if key not in blobs:
            raise ParquetIOError("missing test blob")
        size = 0
        with blobs[key].open("rb") as source:
            while chunk := source.read(65536):
                destination.write(chunk)
                size += len(chunk)
        return size

    def size(key):
        if key not in blobs:
            raise ParquetIOError("missing test blob")
        return blobs[key].stat().st_size

    def get(key):
        if key not in blobs:
            raise ParquetIOError("missing test blob")
        return blobs[key].read_bytes()

    blob_backend = SimpleNamespace(get=get, stored_size=size, download_to=download)

    monkeypatch.setattr(
        "backend.core.tables.transactions.change_rows._get_backend",
        lambda: blob_backend,
    )
    monkeypatch.setattr(
        "backend.core.tables.storage.parquet._get_backend", lambda: blob_backend
    )

    def blob(key, values):
        path = tmp_path / f"{len(blobs)}.parquet"
        data = (
            pa.Table.from_pylist(values)
            if values
            else pa.table(
                {"id": pa.array([], type=pa.int64()), "value": pa.array([], type=pa.string())}
            )
        )
        pq.write_table(data, path, row_group_size=3)
        blobs[key] = path

    def commit(kind, values, parent=None, *, iceberg=False, vectors=None, schema=None):
        if iceberg and not table.columns:
            table.columns = [{"name": "id", "type": "BIGINT"}]
        txid = uuid.uuid4()
        key = f"{txid}.parquet"
        blob(key, values)
        tx = DataTableTransaction(
            id=txid,
            datatable_id=table.id,
            tenant_id=table.tenant_id,
            project_branch_id=table.project_branch_id,
            parent_transaction_id=parent.id if parent else None,
            transaction_type=kind,
            parquet_object_key="iceberg://test/table" if iceberg else key,
            delta_object_key=key if iceberg and kind == "append" else None,
            iceberg_snapshot_id=123 if iceberg else None,
            row_count=len(values),
            committed_at=utcnow(),
            schema_snapshot=schema or table.columns,
            idempotency_key=str(txid),
        )
        db_session.add(tx)
        db_session.flush()
        file = DataTableFile(
            datatable_id=table.id,
            tenant_id=table.tenant_id,
            project_branch_id=table.project_branch_id,
            content="data",
            parquet_object_key=key,
            row_count=len(values),
            begin_transaction_id=txid,
            file_order=0,
        )
        if not iceberg:
            db_session.add(file)
            db_session.flush()
        if vectors:
            vk = f"{txid}-delete.parquet"
            blob(vk, [{"file_id": str(f), "pos": pos} for f, pos in vectors])
            db_session.add(
                DataTableFile(
                    datatable_id=table.id,
                    tenant_id=table.tenant_id,
                    project_branch_id=table.project_branch_id,
                    content="delete",
                    parquet_object_key=vk,
                    row_count=len(vectors),
                    begin_transaction_id=txid,
                    file_order=1,
                )
            )
            db_session.flush()
        table.live_transaction_id = txid
        db_session.add(table)
        db_session.flush()
        return tx, file

    return table, commit, blobs, opened


def collect(session, table, start, end, **kwargs):
    with open_transaction_changes(
        session, datatable=table, from_transaction_id=start.id, to_transaction_id=end.id, **kwargs
    ) as result:
        if isinstance(result, FullSnapshotRequired):
            return result
        return result, list(result.iter_batches())


def test_append_100_decodes_only_delta_and_accounts_for_prior_schema_download(db_session, ledger):
    table, commit, blobs, opened = ledger
    base, _ = commit("snapshot", [{"id": 1, "value": "prior"}])
    base.row_count = 475000
    end, _ = commit(
        "append", [{"id": i, "value": str(i), "__row_id": "internal"} for i in range(100)], base
    )
    result, batches = collect(db_session, table, base, end, batch_rows=13)
    assert result.pure_append and result.inserted_rows == 100 and result.deleted_rows == 0
    assert result.decoded_data_rows == 100
    assert result.schema_acquisition_bytes == blobs[base.parquet_object_key].stat().st_size
    assert result.downloaded_bytes == sum(blobs[k].stat().st_size for k in opened)
    assert sum(len(b.rows) for b in batches) == 100
    assert max(len(b.rows) for b in batches) <= 13
    assert all("__row_id" not in row for b in batches for row in b.rows)
    assert opened == [base.parquet_object_key, end.parquet_object_key]


def test_append_chain_replays_each_commit_once_and_same_snapshot_is_empty(db_session, ledger):
    table, commit, _, opened = ledger
    base, _ = commit("snapshot", [{"id": 0}])
    one, _ = commit("append", [{"id": 1}], base)
    two, _ = commit("append", [{"id": 2}], one)
    result, batches = collect(db_session, table, base, two, columns=["id"])
    assert result.transaction_ids == (one.id, two.id)
    assert [b.rows for b in batches] == [[{"id": 1}], [{"id": 2}]]
    opened.clear()
    result, batches = collect(db_session, table, two, two)
    assert not batches and result.inserted_rows == 0


def test_upsert_emits_old_identity_and_new_identity_without_repeated_tombstones(db_session, ledger):
    table, commit, _, opened = ledger
    base, original = commit("snapshot", [{"id": 1, "value": "old"}])
    previous, old = commit(
        "upsert", [{"id": 1, "value": "middle"}], base, vectors=[(original.id, 0)]
    )
    latest, _ = commit(
        "upsert",
        [{"id": 1, "value": "new"}],
        previous,
        vectors=[(original.id, 0), (old.id, 0), (old.id, 0)],
    )
    result, batches = collect(db_session, table, previous, latest, columns=["value"])
    assert not result.pure_append
    assert result.deleted_rows == 1 and result.inserted_rows == 1
    assert [(b.operation, b.rows) for b in batches] == [
        ("delete", [{"value": "middle"}]),
        ("insert", [{"value": "new"}]),
    ]
    # Original file is acquired only to pin the normal reader schema; its rows are not emitted.
    assert original.parquet_object_key in opened
    assert batches[0].locators == [(old.id, 0)]


def test_upsert_chain_preserves_transitions_and_empty_after_rows(db_session, ledger):
    table, commit, _, _ = ledger
    base, old = commit("snapshot", [{"id": 1, "value": "old"}])
    one, new = commit("upsert", [{"id": 1, "value": "new"}], base, vectors=[(old.id, 0)])
    two, _ = commit("upsert", [], one, vectors=[(old.id, 0), (new.id, 0)])
    result, batches = collect(db_session, table, base, two)
    assert result.deleted_rows == 2 and result.inserted_rows == 1
    assert [b.operation for b in batches] == ["delete", "insert", "delete"]


def test_deletes_select_physical_positions_across_row_groups(db_session, ledger):
    table, commit, _, _ = ledger
    base, old = commit("snapshot", [{"id": i, "value": str(i)} for i in range(30)])
    latest, _ = commit("upsert", [], base, vectors=[(old.id, i) for i in [1, 2, 3, 4, 5, 7, 29]])
    result, batches = collect(db_session, table, base, latest, batch_rows=2)
    assert result.deleted_rows == 7
    assert [r["id"] for b in batches for r in b.rows] == [1, 2, 3, 4, 5, 7, 29]
    assert all(len(b.rows) <= 2 for b in batches)


@pytest.mark.parametrize(
    "kind,iceberg,reason",
    [
        ("snapshot", False, "snapshot_or_uncertified_compaction"),
        ("upsert", True, "iceberg_upsert_has_no_exact_change_evidence"),
    ],
)
def test_unsupported_commits_fallback_before_exposing_rows(
    db_session, ledger, kind, iceberg, reason
):
    table, commit, _, _ = ledger
    base, _ = commit("snapshot", [{"id": 0}])
    one, _ = commit("append", [{"id": 1}], base)
    end, _ = commit(kind, [{"id": 2}], one, iceberg=iceberg)
    end.message = "compaction"
    result = collect(db_session, table, base, end)
    assert isinstance(result, FullSnapshotRequired) and result.reason == reason


def test_iceberg_append_uses_delta_and_missing_delta_falls_back(db_session, ledger):
    table, commit, _, opened = ledger
    base, _ = commit("snapshot", [{"id": 0}], iceberg=True)
    end, _ = commit("append", [{"id": 1}], base, iceberg=True)
    result, batches = collect(db_session, table, base, end)
    assert result.pure_append and batches[0].rows == [{"id": 1}]
    assert opened == [end.delta_object_key]
    end.delta_object_key = None
    db_session.flush()
    result = collect(db_session, table, base, end)
    assert isinstance(result, FullSnapshotRequired) and result.reason == "append_delta_not_retained"


@pytest.mark.parametrize("missing", ["new", "old", "vector"])
def test_missing_blob_never_yields_partial_exact_changes(db_session, ledger, missing):
    table, commit, blobs, _ = ledger
    base, old = commit("snapshot", [{"id": 0}])
    end, _ = commit("upsert", [{"id": 1}], base, vectors=[(old.id, 0)])
    key = {
        "new": end.parquet_object_key,
        "old": base.parquet_object_key,
        "vector": f"{end.id}-delete.parquet",
    }[missing]
    del blobs[key]
    assert isinstance(collect(db_session, table, base, end), FullSnapshotRequired)


def test_scope_and_nonancestor_pins(db_session, ledger):
    table, commit, _, _ = ledger
    base, _ = commit("snapshot", [{"id": 0}])
    end, _ = commit("append", [{"id": 1}], base)
    assert isinstance(collect(db_session, table, end, base), FullSnapshotRequired)
    with tenant_scope(uuid.uuid4()), pytest.raises(ValueError, match="scope mismatch"):
        collect(db_session, table, base, end)
    branch = ProjectBranch(
        project_id=table.project_id,
        tenant_id=table.tenant_id,
        name="foreign-history",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.flush()
    db_session.execute(
        text("UPDATE data_table_transactions SET project_branch_id=:branch WHERE id=:id"),
        {"branch": branch.id, "id": end.id},
    )
    assert isinstance(collect(db_session, table, base, end), FullSnapshotRequired)


def test_missing_native_file_and_bad_delete_position_fallback(db_session, ledger):
    table, commit, _, _ = ledger
    base, old = commit("snapshot", [{"id": 0}])
    end, file = commit("append", [{"id": 1}], base)
    db_session.delete(file)
    db_session.flush()
    assert isinstance(collect(db_session, table, base, end), FullSnapshotRequired)
    bad, _ = commit("upsert", [], base, vectors=[(old.id, 999)])
    result = collect(db_session, table, base, bad)
    assert (
        isinstance(result, FullSnapshotRequired)
        and result.reason == "delete_position_out_of_bounds"
    )


def test_changed_schema_requires_full_reconciliation(db_session, ledger):
    table, commit, _, _ = ledger
    base, _ = commit("snapshot", [{"id": 0}])
    end, _ = commit("append", [{"id": "1"}], base, schema=[{"name": "id", "type": "TEXT"}])
    result = collect(db_session, table, base, end)
    assert isinstance(result, FullSnapshotRequired) and result.reason == "source_schema_changed"


def test_append_does_not_require_history_older_than_certified_baseline(db_session, ledger):
    table, commit, _, opened = ledger
    older, _ = commit("snapshot", [{"id": 0}])
    base, _ = commit("append", [{"id": 1}], older)
    end, _ = commit("append", [{"id": 2}], base)
    # Retention may have severed older ancestry; no before-images are needed here.
    base.parent_transaction_id = None
    db_session.flush()
    result, batches = collect(db_session, table, base, end)
    assert result.pure_append and batches[0].rows == [{"id": 2}]
    assert opened == [older.parquet_object_key, end.parquet_object_key]


def test_foreign_table_ancestor_cannot_certify_delta(db_session, ledger, project):
    table, commit, _, _ = ledger
    base, _ = commit("snapshot", [{"id": 0}])
    end, _ = commit("append", [{"id": 1}], base)
    other = make_datatable(project, "foreign")
    db_session.add(other)
    db_session.flush()
    db_session.execute(
        text("UPDATE data_table_transactions SET datatable_id=:table WHERE id=:id"),
        {"table": other.id, "id": end.id},
    )
    result = collect(db_session, table, base, end)
    assert isinstance(result, FullSnapshotRequired)


def test_cyclic_intervening_history_requires_full_snapshot(db_session, ledger):
    table, commit, _, _ = ledger
    base, _ = commit("snapshot", [{"id": 0}])
    one, _ = commit("append", [{"id": 1}], base)
    two, _ = commit("append", [{"id": 2}], one)
    one.parent_transaction_id = two.id
    db_session.flush()
    result = collect(db_session, table, base, two)
    assert isinstance(result, FullSnapshotRequired)
    assert result.reason == "invalid_or_excessive_transaction_ancestry"


def test_foreign_old_file_cannot_be_used_as_before_image(db_session, ledger, project):
    table, commit, _, _ = ledger
    base, old = commit("snapshot", [{"id": 0}])
    end, _ = commit("upsert", [], base, vectors=[(old.id, 0)])
    other = make_datatable(project, "foreign_file")
    db_session.add(other)
    db_session.flush()
    old.datatable_id = other.id
    db_session.flush()
    result = collect(db_session, table, base, end)
    assert isinstance(result, FullSnapshotRequired)
    assert result.reason == "delete_file_not_visible_at_parent"


def test_cancel_is_not_misreported_as_full_snapshot_fallback(db_session, ledger):
    table, commit, _, _ = ledger
    base, _ = commit("snapshot", [{"id": 0}])
    end, _ = commit("append", [{"id": 1}], base)

    class Cancelled(RuntimeError):
        pass

    def cancel():
        raise Cancelled("cancelled by operator")

    with pytest.raises(Cancelled):
        collect(db_session, table, base, end, cancellation_check=cancel)


def test_pinned_end_does_not_follow_newer_live_transaction(db_session, ledger):
    table, commit, _, opened = ledger
    base, _ = commit("snapshot", [{"id": 0}])
    end, _ = commit("append", [{"id": 1}], base)
    later, _ = commit("append", [{"id": 2}], end)
    result, batches = collect(db_session, table, base, end)
    assert result.to_transaction_id == end.id
    assert batches[0].rows == [{"id": 1}]
    assert later.parquet_object_key not in opened


@pytest.mark.parametrize("declared,expected_type", [("DOUBLE", float), ("TEXT", int)])
def test_delta_normalization_matches_normal_first_file_schema(
    db_session, ledger, declared, expected_type
):
    table, commit, _, _ = ledger
    table.columns = [{"name": "id", "type": declared}]
    base, _ = commit("snapshot", [{"id": 1}])
    end, _ = commit("append", [{"id": 2}], base)
    result, batches = collect(db_session, table, base, end)
    assert type(batches[0].rows[0]["id"]) is expected_type
    assert result.arrow_schema.field("id").type == (
        pa.float64() if expected_type is float else pa.int64()
    )


def test_reserved_scratch_cap_refuses_before_blob_download(db_session, ledger):
    from backend.modules.ontology.tabular_mapping.materialization.scratch_reservations import (
        ScratchReservationCapacityError,
    )

    table, commit, _, opened = ledger
    base, _ = commit("snapshot", [{"id": 0}])
    end, _ = commit("append", [{"id": 1}], base)
    with pytest.raises(ScratchReservationCapacityError):
        collect(db_session, table, base, end, max_scratch_bytes=1)
    assert not opened


def test_reserved_scratch_bounds_each_download_chunk(db_session, ledger, monkeypatch):
    from backend.modules.ontology.tabular_mapping.materialization.scratch_reservations import (
        ScratchReservationCapacityError,
    )

    table, commit, _, _ = ledger
    base, _ = commit("snapshot", [{"id": 0}])
    end, _ = commit("append", [{"id": 1}], base)
    written = []

    def download(key, destination):
        for _ in range(100):
            destination.write(b"x" * 65536)
            written.append(65536)
        return sum(written)

    monkeypatch.setattr(
        "backend.core.tables.transactions.change_rows._get_backend",
        lambda: SimpleNamespace(stored_size=lambda key: 1, download_to=download),
    )
    with pytest.raises(ScratchReservationCapacityError):
        collect(db_session, table, base, end, max_scratch_bytes=100000)
    assert sum(written) <= 100000


def test_staged_changes_release_unused_capacity_before_selection(
    ledger, db_session, monkeypatch, tmp_path
):
    import json
    import tempfile

    from backend.core.tables.transactions.changes import ExactChanges
    from backend.modules.ontology.tabular_mapping.materialization import scratch_reservations
    from backend.modules.ontology.tabular_mapping.materialization.selected_source import (
        SelectedSource,
    )

    table, commit, _blobs, _opened = ledger
    base, _ = commit("snapshot", [{"id": 1, "value": "old"}])
    target, _ = commit("append", [{"id": 2, "value": "new"}], base)
    original = tempfile.TemporaryDirectory
    monkeypatch.setattr(
        tempfile, "TemporaryDirectory", lambda **kwargs: original(dir=tmp_path, **kwargs)
    )
    monkeypatch.setattr(
        scratch_reservations.shutil,
        "disk_usage",
        lambda _: SimpleNamespace(free=2700 * 1024 * 1024),
    )
    with open_transaction_changes(
        db_session, datatable=table, from_transaction_id=base.id, to_transaction_id=target.id
    ) as changes:
        assert isinstance(changes, ExactChanges)
        assert json.loads((tmp_path / ".lodge-native-scratch-reservations.json").read_text()) == {}
        selected = SelectedSource(check=lambda: None)
        try:
            selected.add_keys(["one"])
            assert [row for batch in changes.iter_batches() for row in batch.rows] == [
                {"id": 2, "value": "new"}
            ]
        finally:
            selected.close()


def test_delete_and_readd_same_values_use_distinct_insert_locators(ledger, db_session):
    table, commit, _blobs, _opened = ledger
    values = [{"id": 1, "value": "same"}]
    base, baseline_file = commit("snapshot", values)
    middle, middle_file = commit("upsert", values, base, vectors=[(baseline_file.id, 0)])
    target, target_file = commit("upsert", values, middle, vectors=[(middle_file.id, 0)])
    with open_transaction_changes(
        db_session, datatable=table, from_transaction_id=base.id, to_transaction_id=target.id
    ) as changes:
        inserted = [
            locator
            for batch in changes.iter_batches()
            if batch.operation == "insert"
            for locator in batch.locators
        ]
        assert inserted == [(middle_file.id, 0), (target_file.id, 0)]
        assert len(set(inserted)) == 2
