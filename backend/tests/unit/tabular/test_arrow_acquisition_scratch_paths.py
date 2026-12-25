"""Two acquisitions of one file never share a scratch path.

A pass over a multi-file table that ends early leaves a running download
behind (cancel_futures drops only queued ones), and the next pass fetches the
same file again. With one path per file, one download truncated or unlinked
the other's file, and Scoreboard Cards' roster table failed with
"Failed to open local file ... No such file or directory".
"""

from __future__ import annotations

import threading
import uuid
from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq

from backend.core.tables.duckdb.arrow_acquisition import acquire_file
from backend.core.tables.duckdb.types import BlobUnavailableError


def _stream(tmp_path: Path, fetch) -> SimpleNamespace:
    data_file = SimpleNamespace(id=uuid.uuid4(), parquet_object_key="object-1", row_count=1)
    return SimpleNamespace(
        _data_files=[SimpleNamespace(id=uuid.uuid4()), data_file],
        _scratch_path=tmp_path,
        _fetch_file=fetch,
        _tenant_id=None,
        _record_source=lambda *_args: None,
        _source_metrics_lock=threading.Lock(),
        _scratch_bytes=0,
        _source_metrics=None,
    )


def test_an_abandoned_download_never_removes_a_later_ones_file(tmp_path: Path) -> None:
    source = tmp_path / "source.parquet"
    pq.write_table(pa.table({"id": [1]}), source)
    later_written = threading.Event()
    abandoned_done = threading.Event()

    def fetch(_key: str, destination: Path) -> int:
        if threading.current_thread().name == "abandoned":
            # Still downloading when the next pass starts; finishes last, unreadable.
            later_written.wait(5)
            destination.write_bytes(b"truncated")
        else:
            destination.write_bytes(source.read_bytes())
            later_written.set()
            abandoned_done.wait(5)
        return destination.stat().st_size

    stream = _stream(tmp_path, fetch)
    failures: list[BaseException] = []

    def abandoned() -> None:
        try:
            acquire_file(stream, 1)
        except BlobUnavailableError as exc:
            failures.append(exc)
        finally:
            abandoned_done.set()

    thread = threading.Thread(target=abandoned, name="abandoned")
    thread.start()
    path, schema = acquire_file(stream, 1)
    thread.join(5)

    assert len(failures) == 1
    assert path.exists()
    assert schema.names == ["id"]
