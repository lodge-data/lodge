"""The transaction change-reader call site uses bounded footer acquisition."""
# ruff: noqa: F811

from backend.core.tables.transactions import change_rows
from backend.tests.integration.operations.test_transaction_changes import collect, ledger  # noqa: F401


def test_append_reads_prior_footer_without_downloading_prior_rows(db_session, ledger, monkeypatch):
    table, commit, blobs, opened = ledger
    backend = change_rows._get_backend()
    range_bytes = []

    def download_range(key, destination, *, offset, length):
        with blobs[key].open("rb") as source:
            source.seek(offset)
            data = source.read(length)
        assert len(data) == length
        destination.write(data)
        range_bytes.append(length)
        return length

    backend.download_range_to = download_range
    from backend.modules.object_storage.range_reader import PlainRangeReader

    backend.range_reader = lambda key: PlainRangeReader(backend, key)
    monkeypatch.setattr(change_rows, "_get_backend", lambda: backend)
    base, _ = commit("snapshot", [{"id": 1, "value": "prior"}])
    end, _ = commit("append", [{"id": 2, "value": "new"}], base)
    result, batches = collect(db_session, table, base, end)
    assert result.decoded_data_rows == 1
    assert result.schema_acquisition_bytes == sum(range_bytes)
    assert 0 < result.schema_acquisition_bytes < blobs[base.parquet_object_key].stat().st_size
    assert result.downloaded_bytes == sum(blobs[k].stat().st_size for k in opened) + sum(
        range_bytes
    )
    assert opened == [end.parquet_object_key]
    assert [batch.rows for batch in batches] == [[{"id": 2, "value": "new"}]]


def test_upsert_ranges_read_exact_old_rows_at_pinned_snapshot(db_session, ledger, monkeypatch):
    import pyarrow as pa
    import pyarrow.parquet as pq

    from backend.modules.object_storage.range_reader import PlainRangeReader

    table, commit, blobs, opened = ledger
    backend = change_rows._get_backend()
    transferred = []

    def download_range(key, destination, *, offset, length):
        with blobs[key].open("rb") as source:
            source.seek(offset)
            data = source.read(length)
        assert len(data) == length
        destination.write(data)
        transferred.append((key, length))
        return length

    backend.download_range_to = download_range
    backend.range_reader = lambda key: PlainRangeReader(backend, key)
    monkeypatch.setattr(change_rows, "_get_backend", lambda: backend)
    values = [{"id": i, "value": str(i) + "x" * 40000} for i in range(120)]
    base, old_file = commit("snapshot", values)
    pq.write_table(
        pa.Table.from_pylist(values),
        blobs[base.parquet_object_key],
        row_group_size=10,
        compression="NONE",
        use_dictionary=False,
    )
    end, _ = commit(
        "upsert",
        [{"id": 11, "value": "updated"}, {"id": 82, "value": "updated"}],
        base,
        vectors=[(old_file.id, 11), (old_file.id, 82)],
    )
    future, _ = commit("append", [{"id": 999, "value": "future"}], end)
    result, batches = collect(db_session, table, base, end)
    assert table.live_transaction_id == future.id
    assert result.decoded_data_rows == 22
    assert result.deleted_rows == result.inserted_rows == 2
    assert [r for b in batches if b.operation == "delete" for r in b.rows] == [
        values[11],
        values[82],
    ]
    assert [loc for b in batches if b.operation == "delete" for loc in b.locators] == [
        (old_file.id, 11),
        (old_file.id, 82),
    ]
    assert [r for b in batches if b.operation == "insert" for r in b.rows] == [
        {"id": 11, "value": "updated"},
        {"id": 82, "value": "updated"},
    ]
    assert base.parquet_object_key not in opened and future.parquet_object_key not in opened
    assert result.downloaded_bytes == sum(n for _, n in transferred) + sum(
        blobs[k].stat().st_size for k in opened
    )
    assert (
        sum(n for key, n in transferred if key == base.parquet_object_key)
        < blobs[base.parquet_object_key].stat().st_size // 3
    )
