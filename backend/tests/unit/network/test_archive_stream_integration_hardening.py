from __future__ import annotations

import shutil
import tempfile
import time
import uuid
from pathlib import Path
from types import SimpleNamespace

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from backend.core.tables.storage import archive_stream
from backend.core.tables.storage.archive import DataTableArchiveError
from backend.core.tables.storage.row_scan import filter_rows
from backend.tests.support.table_access import system_governor


def _datatable() -> SimpleNamespace:
    return SimpleNamespace(
        archived_parquet_key="archive/object.parquet",
        tenant_id=uuid.uuid4(),
    )


def _fetch_from(source: Path):
    def fetch(_key: str, destination: Path) -> int:
        shutil.copyfile(source, destination)
        return destination.stat().st_size

    return fetch


@pytest.mark.parametrize("offset", [0, 1, 5, 20])
@pytest.mark.parametrize("limit", [None, 0, 1, 4, 10])
@pytest.mark.parametrize("batch_rows", [1, 3, 7])
def test_integration_archive_slicing_matches_legacy_filter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, offset: int, limit: int | None, batch_rows: int
) -> None:
    rows = [{"id": index, "group": index % 3, "keep": index % 2 == 0} for index in range(27)]
    source = tmp_path / "archive.parquet"
    pq.write_table(pa.Table.from_pylist(rows), source)
    monkeypatch.setattr(archive_stream, "fetch_parquet_blob_to_path", _fetch_from(source))
    predicates = {"keep": lambda value: value is True, "group": lambda value: value != 1}
    stop = None if limit is None else offset + limit
    expected = filter_rows(rows[offset:stop], predicates)

    with archive_stream.open_archive_arrow_stream(
        _datatable(), governor=system_governor()
    ) as stream:
        raw = [
            row
            for batch in stream.iter_batches(
                row_offset=offset, row_cap=limit, max_batch_rows=batch_rows
            )
            for row in batch.to_pylist()
        ]
    assert filter_rows(raw, predicates) == expected


def test_integration_archive_empty_projection_and_repeated_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "internal-only.parquet"
    pq.write_table(pa.table({"__row_id": [1, 2, 3]}), source)
    monkeypatch.setattr(archive_stream, "fetch_parquet_blob_to_path", _fetch_from(source))

    with archive_stream.open_archive_arrow_stream(
        _datatable(), governor=system_governor()
    ) as stream:
        first = list(stream.iter_batches(columns=[], max_batch_rows=2))
        second = list(stream.iter_batches(columns=[], max_batch_rows=2))

    assert [(batch.num_rows, batch.num_columns) for batch in first] == [(2, 0), (1, 0)]
    assert [batch.to_pylist() for batch in second] == [[{}, {}], [{}]]


def test_integration_archive_direct_call_binds_datatable_tenant(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "archive.parquet"
    pq.write_table(pa.table({"id": [1]}), source)
    seen: list[uuid.UUID] = []

    class Scope:
        def __enter__(self):
            seen.append(datatable.tenant_id)

        def __exit__(self, *_args):
            return False

    datatable = _datatable()
    monkeypatch.setattr(archive_stream, "fetch_parquet_blob_to_path", _fetch_from(source))
    monkeypatch.setattr(archive_stream, "datatable_storage_scope", lambda tenant: Scope())

    with archive_stream.open_archive_arrow_stream(datatable, governor=system_governor()):
        pass
    assert seen == [datatable.tenant_id]


def test_integration_archive_malformed_footer_has_domain_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "archive.parquet"
    pq.write_table(pa.table({"id": [1]}), source)
    monkeypatch.setattr(archive_stream, "fetch_parquet_blob_to_path", _fetch_from(source))

    def broken(_path: Path):
        raise pa.ArrowNotImplementedError("unsupported footer")

    monkeypatch.setattr(pq, "ParquetFile", broken)
    metrics: dict[str, float] = {}
    with pytest.raises(DataTableArchiveError, match="parquet read failed"):
        with archive_stream.open_archive_arrow_stream(
            _datatable(), governor=system_governor(), source_metrics=metrics
        ):
            pass
    assert metrics["scratch_active_bytes"] == 0


def test_integration_archive_partial_close_cleans_scratch_and_records_fetch_wait(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source = tmp_path / "archive.parquet"
    pq.write_table(pa.table({"id": list(range(8))}), source)
    created: list[Path] = []
    real_temporary_directory = tempfile.TemporaryDirectory

    def temporary_directory(*args, **kwargs):
        scratch = real_temporary_directory(*args, dir=tmp_path, **kwargs)
        created.append(Path(scratch.name))
        return scratch

    def fetch(_key: str, destination: Path) -> int:
        time.sleep(0.01)
        shutil.copyfile(source, destination)
        return destination.stat().st_size

    metrics: dict[str, float] = {}
    monkeypatch.setattr(archive_stream.tempfile, "TemporaryDirectory", temporary_directory)
    monkeypatch.setattr(archive_stream, "fetch_parquet_blob_to_path", fetch)
    with archive_stream.open_archive_arrow_stream(
        _datatable(), governor=system_governor(), source_metrics=metrics
    ) as stream:
        batches = stream.iter_batches(max_batch_rows=2)
        assert next(batches).num_rows == 2
        assert created[0].exists()
    assert not created[0].exists()
    assert metrics["fetch_wait_seconds"] >= 0.01
    assert metrics["scratch_active_bytes"] == 0
