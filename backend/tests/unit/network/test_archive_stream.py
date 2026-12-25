"""Bounded archive Arrow-stream resource and slicing contracts."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from backend.core.tables.storage import archive_stream
from backend.core.tables.storage.archive import DataTableArchiveError
from backend.tests.support.table_access import system_governor


def test_archive_stream_is_rereadable_bounded_and_cleans_scratch(tmp_path, monkeypatch) -> None:
    source = tmp_path / "source.parquet"
    pq.write_table(pa.table({"id": list(range(9)), "name": [f"n{i}" for i in range(9)]}), source)
    created: list[Path] = []
    real_temporary_directory = tempfile.TemporaryDirectory

    def _temporary_directory(*args, **kwargs):
        scratch = real_temporary_directory(*args, dir=tmp_path, **kwargs)
        created.append(Path(scratch.name))
        return scratch

    def _fetch(_key: str, destination: Path) -> int:
        shutil.copyfile(source, destination)
        return destination.stat().st_size

    monkeypatch.setattr(archive_stream.tempfile, "TemporaryDirectory", _temporary_directory)
    monkeypatch.setattr(archive_stream, "fetch_parquet_blob_to_path", _fetch)
    datatable = SimpleNamespace(archived_parquet_key="archive.parquet")

    with archive_stream.open_archive_arrow_stream(datatable, governor=system_governor()) as stream:
        first = list(stream.iter_batches(row_offset=2, row_cap=5, max_batch_rows=2, columns=["id"]))
        second = list(
            stream.iter_batches(row_offset=2, row_cap=5, max_batch_rows=2, columns=["id"])
        )
        assert [batch.num_rows for batch in first] == [2, 2, 1]
        assert pa.concat_tables(first).column("id").to_pylist() == [2, 3, 4, 5, 6]
        assert pa.concat_tables(second).equals(pa.concat_tables(first))
        assert all(path.exists() for path in created)

    assert created
    assert all(not path.exists() for path in created)


def test_archive_stream_sanitizes_later_batch_decode_failure(tmp_path, monkeypatch) -> None:
    source = tmp_path / "source.parquet"
    pq.write_table(pa.table({"id": list(range(9))}), source, row_group_size=3)
    created: list[Path] = []
    real_temporary_directory = tempfile.TemporaryDirectory
    real_parquet_file = pq.ParquetFile

    def _temporary_directory(*args, **kwargs):
        scratch = real_temporary_directory(*args, dir=tmp_path, **kwargs)
        created.append(Path(scratch.name))
        return scratch

    class _FailsAfterFirstBatch:
        def __init__(self, path) -> None:
            self._path = path
            self._inner = real_parquet_file(path)
            self.schema_arrow = self._inner.schema_arrow
            self.metadata = self._inner.metadata

        def iter_batches(self, **kwargs):
            yield next(self._inner.iter_batches(**kwargs))
            raise pa.ArrowInvalid(f"corrupt data page at {self._path}")

        def close(self) -> None:
            self._inner.close()

    def _fetch(_key: str, destination: Path) -> int:
        shutil.copyfile(source, destination)
        return destination.stat().st_size

    monkeypatch.setattr(archive_stream.tempfile, "TemporaryDirectory", _temporary_directory)
    monkeypatch.setattr(archive_stream, "fetch_parquet_blob_to_path", _fetch)
    monkeypatch.setattr(pq, "ParquetFile", _FailsAfterFirstBatch)
    datatable = SimpleNamespace(archived_parquet_key="archive.parquet")

    with pytest.raises(DataTableArchiveError) as caught:
        with archive_stream.open_archive_arrow_stream(
            datatable, governor=system_governor()
        ) as stream:
            list(stream.iter_batches(max_batch_rows=3))

    assert "lodge-archive-read" not in str(caught.value)
    assert created and all(not path.exists() for path in created)


def test_archive_resume_skips_complete_parquet_row_groups(tmp_path, monkeypatch) -> None:
    source = tmp_path / "source.parquet"
    pq.write_table(pa.table({"id": list(range(12))}), source, row_group_size=4)
    real_parquet_file = pq.ParquetFile
    observed: list[list[int]] = []

    class RecordingParquetFile:
        def __init__(self, path) -> None:
            self._inner = real_parquet_file(path)
            self.schema_arrow = self._inner.schema_arrow
            self.metadata = self._inner.metadata

        def iter_batches(self, **kwargs):
            observed.append(kwargs["row_groups"])
            yield from self._inner.iter_batches(**kwargs)

        def close(self) -> None:
            self._inner.close()

    def _fetch(_key: str, destination: Path) -> int:
        shutil.copyfile(source, destination)
        return destination.stat().st_size

    monkeypatch.setattr(archive_stream, "fetch_parquet_blob_to_path", _fetch)
    monkeypatch.setattr(pq, "ParquetFile", RecordingParquetFile)
    datatable = SimpleNamespace(archived_parquet_key="archive.parquet")
    with archive_stream.open_archive_arrow_stream(datatable, governor=system_governor()) as stream:
        rows = list(stream.iter_batches(row_offset=5, max_batch_rows=4))

    assert [row["id"] for batch in rows for row in batch.to_pylist()] == list(range(5, 12))
    assert observed == [[1], [2]]
