from __future__ import annotations

import shutil
import uuid
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq

from backend.core.tables.access import resolve
from backend.core.tables.storage import tiered_read


def test_archive_fallback_reads_bounded_batches_without_pandas(tmp_path, monkeypatch) -> None:
    source = tmp_path / "archive.parquet"
    pq.write_table(pa.table({"id": list(range(41)), "body": ["x"] * 41}), source)
    downloaded: list[str] = []

    def fetch(key: str, destination) -> int:
        downloaded.append(key)
        shutil.copyfile(source, destination)
        return destination.stat().st_size

    monkeypatch.setattr(
        "backend.core.tables.storage.archive_stream.fetch_parquet_blob_to_path", fetch
    )
    monkeypatch.setattr(
        "backend.core.tables.storage.archive.read_parquet_archive",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(
            AssertionError("archive fallback must not use pandas")
        ),
    )
    datatable = SimpleNamespace(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        tenant_id=None,
        live_transaction_id=None,
        archived_parquet_key="archive/object.parquet",
    )

    # There is no session to look a reader up in; read as a system worker does.
    monkeypatch.setattr(resolve, "worker_system_access_active", lambda: True)
    metrics: dict[str, float] = {}
    with tiered_read._open_row_stream(
        SimpleNamespace(),
        datatable,
        offset=5,
        limit=12,
        batch_rows=4,
        source_metrics=metrics,
    ) as stream:
        batches = list(stream.iter_batches())

    assert [row for batch in batches for row in batch] == [
        {"id": index, "body": "x"} for index in range(5, 17)
    ]
    assert max(len(batch) for batch in batches) <= 4
    assert sum(len(batch) for batch in batches) == 12
    assert stream.row_count == 12
    assert downloaded == ["archive/object.parquet"]
    assert metrics["file_count"] == 1
    assert metrics["decode_batches"] >= 3
    assert metrics["decode_rows"] >= 12
    assert metrics["compressed_bytes_fetched"] > 0
    assert metrics["scratch_active_bytes"] == 0
    assert metrics["scratch_peak_bytes"] > 0
