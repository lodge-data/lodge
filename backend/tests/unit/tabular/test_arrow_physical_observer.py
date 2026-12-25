"""Native file observers retain physical offsets before masks and coercion."""

import shutil
import uuid
from types import SimpleNamespace

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from backend.core.tables.access.scope import ACCESS_TUPLE_COLUMN
from backend.core.tables.duckdb.arrow_stream import DataTableArrowStream
from backend.core.tables.storage.tiered_read import _row_stream_over
from backend.tests.support.table_access import system_governor, viewer_governor


@pytest.mark.parametrize("lazy", [False, True])
def test_observer_sees_physical_rows_before_delete_and_predicate(tmp_path, lazy):
    path = tmp_path / "input.parquet"
    pq.write_table(pa.table({"id": list(range(6))}), path, row_group_size=2)
    file = SimpleNamespace(id=uuid.uuid4(), row_count=6, parquet_object_key="file")
    scratch = tmp_path / "scratch"
    scratch.mkdir()

    def fetch(key, destination):
        shutil.copyfile(path, destination)
        return destination.stat().st_size

    stream = DataTableArrowStream(
        governor=system_governor(),
        spilled=[] if lazy else [(file, path)],
        delete_positions={file.id: np.array([1, 4])},
        schema=pa.schema([("id", pa.float64())]),
        column_names=["id"],
        live_row_count=4,
        data_files=[file] if lazy else None,
        scratch_path=scratch if lazy else None,
        fetch_file=fetch if lazy else None,
    )
    tiered = _row_stream_over(
        stream,
        snapshot_token="pinned",
        include_internal_columns=False,
        row_filter={"id": lambda value: value % 2 == 1},
        limit=None,
        offset=0,
        batch_rows=2,
        target_batch_bytes=1024,
    )
    observed = []
    assert tiered.set_physical_batch_observer is not None
    tiered.set_physical_batch_observer(
        lambda file, start, batch, count, schema: observed.append(
            (file.id, start, batch.to_pylist(), count, schema)
        )
    )
    actual = [r for batch in tiered.iter_batches() for r in batch]
    assert actual == [{"id": 3.0}, {"id": 5.0}]
    assert [r for _, _, batch, _, _ in observed for r in batch] == [
        {"id": float(i)} for i in range(6)
    ]
    assert [start for _, start, _, _, _ in observed] == [0, 2, 4]
    assert all(
        fid == file.id and count == 6 and schema.field("id").type == pa.float64()
        for fid, _, _, count, schema in observed
    )


def test_limited_offset_observation_does_not_invent_complete_physical_coverage(tmp_path):
    path = tmp_path / "input.parquet"
    pq.write_table(pa.table({"id": list(range(30))}), path, row_group_size=3)
    file = SimpleNamespace(id=uuid.uuid4(), row_count=30, parquet_object_key="file")
    stream = DataTableArrowStream(
        governor=system_governor(),
        spilled=[],
        delete_positions={},
        schema=pa.schema([("id", pa.int64())]),
        column_names=["id"],
        live_row_count=30,
        data_files=[file],
        scratch_path=tmp_path,
        fetch_file=lambda key, destination: (
            shutil.copyfile(path, destination),
            path.stat().st_size,
        )[1],
    )
    observed = []
    stream.physical_batch_observer = lambda file, start, batch, count, schema: observed.append(
        (start, batch.num_rows, count)
    )
    assert [r for b in stream.iter_batches(row_offset=12, row_cap=2) for r in b.to_pylist()] == [
        {"id": 12},
        {"id": 13},
    ]
    assert observed[0][0] == 12
    assert all(count == 30 for _, _, count in observed)


@pytest.mark.parametrize("offset", [0, 2])
def test_deleted_and_offset_files_are_not_downloaded_by_lookahead(tmp_path, offset):
    files = []
    for index in range(4):
        source = tmp_path / f"source-{index}.parquet"
        pq.write_table(pa.table({"id": [index * 2, index * 2 + 1]}), source)
        files.append(SimpleNamespace(id=uuid.uuid4(), row_count=2, parquet_object_key=str(source)))
    downloaded = []

    def fetch(key, destination):
        assert key not in {files[1].parquet_object_key, files[3].parquet_object_key}
        downloaded.append(key)
        shutil.copyfile(key, destination)
        return destination.stat().st_size

    stream = DataTableArrowStream(
        governor=system_governor(),
        spilled=[],
        delete_positions={files[i].id: np.array([0, 1]) for i in [1, 3]},
        schema=pa.schema([("id", pa.int64())]),
        column_names=["id"],
        live_row_count=4,
        data_files=files,
        scratch_path=tmp_path,
        fetch_file=fetch,
    )
    actual = [
        row
        for batch in stream.iter_batches(row_offset=offset, max_batch_rows=1)
        for row in batch.to_pylist()
    ]
    assert actual == ([{"id": 0}, {"id": 1}, {"id": 4}, {"id": 5}][offset:])
    assert set(downloaded) == {
        file.parquet_object_key for file in ([files[0], files[2]] if offset == 0 else [files[2]])
    }


@pytest.mark.parametrize(
    ("governor", "offers_hook"),
    [(system_governor(), True), (viewer_governor(visible=()), False)],
    ids=["system", "masked-viewer"],
)
def test_only_an_unmasked_stream_offers_a_physical_observer(tmp_path, governor, offers_hook):
    """A masked reader gets no hook, so a consumer takes its unobserved path."""
    path = tmp_path / "input.parquet"
    pq.write_table(pa.table({"id": [1, 2], ACCESS_TUPLE_COLUMN: [str(uuid.uuid4())] * 2}), path)
    file = SimpleNamespace(id=uuid.uuid4(), row_count=2, parquet_object_key="file")
    stream = DataTableArrowStream(
        governor=governor,
        spilled=[(file, path)],
        delete_positions={},
        schema=pa.schema([("id", pa.int64()), (ACCESS_TUPLE_COLUMN, pa.string())]),
        column_names=["id"],
        live_row_count=2,
    )
    tiered = _row_stream_over(
        stream,
        snapshot_token="pinned",
        include_internal_columns=False,
        row_filter=None,
        limit=None,
        offset=0,
        batch_rows=2,
        target_batch_bytes=1024,
    )

    assert (tiered.set_physical_batch_observer is not None) is offers_hook
