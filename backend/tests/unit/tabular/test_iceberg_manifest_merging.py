"""Frequent small commits must not leave an ever-growing manifest read set."""

import pyarrow as pa
import pytest
from pyiceberg.catalog.sql import SqlCatalog

from backend.core.tables.iceberg.writer import ensure_table, iceberg_append


@pytest.fixture
def catalog(tmp_path):
    return SqlCatalog(
        "manifest_test", uri="sqlite:///:memory:", warehouse=str(tmp_path / "warehouse")
    )


@pytest.mark.parametrize("legacy", [False, True])
def test_small_commits_bound_manifests_without_losing_history(catalog, legacy):
    identifier = ("test", "events")
    schema = pa.schema([pa.field("id", pa.int64())])
    if legacy:
        catalog.create_namespace("test")
        table = catalog.create_table(identifier, schema=schema)
        for value in range(12):
            table.append(pa.table({"id": [value]}, schema=schema))
        historical = table.current_snapshot().snapshot_id
        assert len(table.current_snapshot().manifests(table.io)) == 12
    table = ensure_table(catalog, identifier, schema)
    start = 12 if legacy else 0
    first_snapshot = None
    for value in range(start, 36):
        result = iceberg_append(
            table, pa.table({"id": [value]}, schema=schema), idempotency_key=f"event-{value}"
        )
        first_snapshot = first_snapshot or result.snapshot_id
        assert len(table.current_snapshot().manifests(table.io)) < 10
    assert table.scan().to_arrow().num_rows == 36
    assert len(table.snapshots()) == 36
    expected = 12 if legacy else 1
    snapshot_id = historical if legacy else first_snapshot
    assert table.scan(snapshot_id=snapshot_id).to_arrow().num_rows == expected
    retried = iceberg_append(
        table, pa.table({"id": [35]}, schema=schema), idempotency_key="event-35"
    )
    assert retried.total_records == 36
    assert len(table.snapshots()) == 36


def test_existing_explicit_manifest_configuration_is_preserved(catalog):
    identifier = ("test", "explicit")
    schema = pa.schema([pa.field("id", pa.int64())])
    catalog.create_namespace("test")
    catalog.create_table(identifier, schema=schema, properties={
        "commit.manifest-merge.enabled": "false",
        "commit.manifest.min-count-to-merge": "25",
    })
    table = ensure_table(catalog, identifier, schema)
    assert table.properties["commit.manifest-merge.enabled"] == "false"
    assert table.properties["commit.manifest.min-count-to-merge"] == "25"
