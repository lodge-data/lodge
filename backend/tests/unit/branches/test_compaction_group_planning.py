"""Pure planning rules for streaming compaction groups (no database)."""

from __future__ import annotations

import uuid

from backend.core.tables.transactions.compaction_groups import plan_next_group
from backend.models.tables.files import CONTENT_DATA, DataTableFile


def _file(rows: int, size: int = 1) -> DataTableFile:
    return DataTableFile(
        id=uuid.uuid4(),
        tenant_id=None,
        datatable_id=uuid.uuid4(),
        content=CONTENT_DATA,
        parquet_object_key=f"k/{uuid.uuid4()}.parquet",
        row_count=rows,
        size_bytes=size,
        begin_transaction_id=uuid.uuid4(),
        end_transaction_id=None,
        file_order=0,
        row_id_start=0,
        metadata_json={},
    )


def _plan(files, deletes=None, *, max_rows=250, max_bytes=1 << 30):
    return plan_next_group(
        files, deletes or {}, lambda f: f.size_bytes, max_rows=max_rows, max_bytes=max_bytes
    )


def test_many_small_files_pack_up_to_the_row_bound_in_order() -> None:
    files = [_file(100) for _ in range(275)]
    group = _plan(files, max_rows=250)
    assert group is not None
    assert group.files == files[:2]
    assert group.live_rows == 200 <= 250


def test_sealed_output_is_never_regrouped_so_runs_terminate() -> None:
    merged = _file(200)  # >= half of 250: sealed
    tail = [_file(100), _file(100)]
    group = _plan([merged, *tail], max_rows=250)
    assert group is not None
    assert group.files == tail
    assert _plan([merged, _file(200)], max_rows=250) is None


def test_lone_small_file_without_deletes_is_already_compact() -> None:
    assert _plan([_file(10)]) is None
    lone_with_deletes = _file(10)
    group = _plan([lone_with_deletes], {lone_with_deletes.id: 3})
    assert group is not None and group.has_deletes and group.live_rows == 7


def test_byte_bound_closes_a_group_and_seals_wide_files() -> None:
    wide = _file(10, size=600)
    small = [_file(10, size=100), _file(10, size=100), _file(10, size=100)]
    group = _plan([*small, wide], max_bytes=1000)
    assert group is not None
    assert group.files == small
    assert group.stored_bytes == 300
    # A wide file at or above half the byte bound is sealed on its own.
    assert _plan([wide, _file(10, size=100)], max_bytes=1000) is None


def test_oversize_file_with_deletes_is_rewritten_alone() -> None:
    big = _file(1_000)
    after = _file(10)
    group = _plan([big, after], {big.id: 1}, max_rows=250)
    assert group is not None
    assert group.files == [big]
