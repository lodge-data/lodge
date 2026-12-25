"""Bounded-reader contracts for Iceberg source projection."""

from __future__ import annotations

import pyarrow as pa
import pytest

from backend.core.tables.duckdb.arrow_stream import DataTableArrowStream
from backend.tests.support.table_access import system_governor

pytestmark = pytest.mark.unit


def test_iceberg_reader_is_lazy_and_receives_column_projection() -> None:
    schema = pa.schema([("id", pa.int64()), ("payload", pa.string())])
    opened: list[tuple[str, ...] | None] = []

    def reader(columns):
        opened.append(tuple(columns) if columns else None)
        selected = ["id", "payload"] if not columns else list(columns)
        yield pa.RecordBatch.from_pydict(
            {name: ([1, 2] if name == "id" else ["a", "b"]) for name in selected},
            schema=pa.schema([schema.field(name) for name in selected]),
        )

    stream = DataTableArrowStream(
        governor=system_governor(),
        spilled=[],
        delete_positions={},
        schema=schema,
        column_names=list(schema.names),
        live_row_count=2,
        batch_reader_factory=reader,
    )

    batches = stream.iter_batches(columns=["id"])
    assert opened == []
    assert next(batches).to_pylist() == [{"id": 1}, {"id": 2}]
    assert opened == [("id",)]


def test_iceberg_reader_stops_after_bounded_offset_and_cap() -> None:
    schema = pa.schema([("id", pa.int64())])
    decoded_batches: list[int] = []

    def reader(_columns):
        for start in range(0, 6, 2):
            decoded_batches.append(start)
            yield pa.RecordBatch.from_pydict({"id": [start, start + 1]}, schema=schema)

    stream = DataTableArrowStream(
        governor=system_governor(),
        spilled=[],
        delete_positions={},
        schema=schema,
        column_names=["id"],
        live_row_count=6,
        batch_reader_factory=reader,
    )

    result = list(stream.iter_batches(row_offset=4, row_cap=1))

    assert [row for batch in result for row in batch.to_pylist()] == [{"id": 4}]
    assert decoded_batches == [0, 2, 4]
    assert stream._materialized is None
