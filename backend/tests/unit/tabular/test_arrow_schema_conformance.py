"""Schema conformance preserves values with bounded column metadata work."""

import pyarrow as pa
import pytest

from backend.core.tables.duckdb.merge import _conform_to_schema


class ObservedTable:
    def __init__(self, table):
        self.table = table
        self.name_reads = 0

    @property
    def schema(self):
        return self.table.schema

    @property
    def num_rows(self):
        return self.table.num_rows

    @property
    def column_names(self):
        self.name_reads += 1
        return self.table.column_names

    def column(self, name):
        return self.table.column(name)


def test_wide_conformance_reads_column_metadata_once_and_preserves_values():
    table = pa.table({f"c{i}": pa.chunked_array([[i], [None]]) for i in range(678)})
    schema = pa.schema(
        [
            pa.field("absent", pa.string()),
            *[
                pa.field(f"c{i}", pa.float64() if i == 0 else pa.int64())
                for i in reversed(range(678))
            ],
        ]
    )
    observed = ObservedTable(table)
    result = _conform_to_schema(observed, schema)
    assert observed.name_reads == 1
    assert result.schema == schema
    assert result.column("absent").to_pylist() == [None, None]
    for i in range(678):
        assert result.column(f"c{i}").to_pylist() == [float(i) if i == 0 else i, None]
    assert (
        result.column("c677").chunk(0).buffers()[1].address
        == table.column("c677").chunk(0).buffers()[1].address
    )


def test_equal_schema_reuses_table_without_materializing_names():
    observed = ObservedTable(pa.table({"value": [1, None]}))
    assert _conform_to_schema(observed, observed.schema) is observed
    assert observed.name_reads == 0


def test_invalid_cast_still_fails():
    with pytest.raises(pa.ArrowInvalid):
        _conform_to_schema(pa.table({"value": ["invalid"]}), pa.schema([("value", pa.int64())]))
