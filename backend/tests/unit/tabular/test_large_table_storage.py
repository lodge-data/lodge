"""A long table is written, hashed and previewed a slice at a time.

Each piece must give exactly what handling the whole table at once gives.
"""

from __future__ import annotations

import io

import numpy as np
import pandas as pd
import pyarrow.parquet as pq
import pytest

from backend.core.tables.storage import parquet
from backend.core.tables.transactions import fingerprint


class _Store:
    def __init__(self) -> None:
        self.blobs: dict[str, bytes] = {}

    def get(self, key: str) -> bytes:
        return self.blobs[key]


@pytest.fixture
def store(monkeypatch: pytest.MonkeyPatch) -> _Store:
    memory = _Store()
    monkeypatch.setattr(parquet, "_get_backend", lambda: memory)
    monkeypatch.setattr(
        parquet,
        "_put_with_retry",
        lambda _backend, key, body: memory.blobs.__setitem__(key, body()),
    )
    return memory


def _frame() -> pd.DataFrame:
    # "late" is empty through the first slices; "mixed" holds numbers and text.
    return pd.DataFrame(
        {
            "id": range(25),
            "late": [None] * 20 + ["x"] * 5,
            "score": [np.nan if i % 7 == 0 else i / 2 for i in range(25)],
            "when": pd.date_range("2026-01-01", periods=25, tz="UTC"),
            "empty": [None] * 25,
        }
    )


@pytest.mark.parametrize("mixed", [False, True])
def test_a_sliced_write_stores_the_same_table(
    store: _Store, monkeypatch: pytest.MonkeyPatch, mixed: bool
) -> None:
    frame = _frame()
    if mixed:
        frame["mixed"] = [*range(24), "n/a"]
    parquet.write_parquet_blob(frame, "whole")
    monkeypatch.setattr(parquet, "ENCODE_SLICE_ROWS", 4)
    parquet.write_parquet_blob(frame, "sliced")

    whole, sliced = (pq.read_table(io.BytesIO(store.blobs[k])) for k in ("whole", "sliced"))
    assert sliced.schema.equals(whole.schema)
    assert sliced.equals(whole)
    assert pq.ParquetFile(io.BytesIO(store.blobs["sliced"])).num_row_groups == 7
    pd.testing.assert_frame_equal(
        parquet.read_parquet_blob("sliced"), parquet.read_parquet_blob("whole")
    )


@pytest.mark.parametrize("rows", [0, 3, 6, 25, 40])
def test_a_head_read_is_the_start_of_the_whole_table(
    store: _Store, monkeypatch: pytest.MonkeyPatch, rows: int
) -> None:
    monkeypatch.setattr(parquet, "ENCODE_SLICE_ROWS", 4)
    parquet.write_parquet_blob(_frame(), "t")

    head = parquet.read_parquet_blob_head("t", rows=rows)

    whole = parquet.read_parquet_blob_as_arrow("t")
    assert head.schema.equals(whole.schema)
    assert head.equals(whole.slice(0, rows))


def test_a_column_hashes_the_same_in_slices(monkeypatch: pytest.MonkeyPatch) -> None:
    column = pd.Series([1, "1", None, 2.5, "x", True, ["a"]] * 5, dtype=object)
    whole = fingerprint._column_digest(column)
    monkeypatch.setattr(fingerprint, "_HASH_SLICE_ROWS", 3)
    assert fingerprint._column_digest(column) == whole
