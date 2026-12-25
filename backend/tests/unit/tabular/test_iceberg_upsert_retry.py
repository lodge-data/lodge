"""A ledger rollback must relink the completed Iceberg upsert snapshot."""

from __future__ import annotations

import uuid

import pyarrow as pa
import pytest

from backend.core.tables.iceberg.writer import (
    LODGE_IDEMPOTENCY_PROP,
    ensure_table,
    iceberg_append,
    iceberg_upsert,
)
from backend.tests.unit.tabular.test_iceberg_writer import iceberg_catalog  # noqa: F401, F811

pytestmark = pytest.mark.integration


def test_retry_relinks_final_upsert_snapshot(iceberg_catalog):  # noqa: F811
    identifier = (f"p_{uuid.uuid4().hex}", "retry_upsert")
    schema = pa.schema([pa.field("id", pa.int64()), pa.field("value", pa.string())])
    table = ensure_table(iceberg_catalog, identifier, schema)
    iceberg_append(
        table,
        pa.table({"id": [1, 2], "value": ["old", "keep"]}, schema=schema),
        idempotency_key="initial",
    )
    incoming = pa.table({"id": [1], "value": ["updated"]}, schema=schema)
    committed = iceberg_upsert(table, incoming, join_cols=["id"], idempotency_key="update")
    reloaded = iceberg_catalog.load_table(identifier)
    matching = [
        s for s in reloaded.snapshots() if (s.summary or {}).get(LODGE_IDEMPOTENCY_PROP) == "update"
    ]
    assert len(matching) >= 2  # Exercise the real delete/append sequence.
    retried = iceberg_upsert(reloaded, incoming, join_cols=["id"], idempotency_key="update")
    assert retried == committed
    assert retried.total_records == 2
    assert reloaded.scan(snapshot_id=retried.snapshot_id).to_arrow().to_pydict() == (
        table.scan(snapshot_id=committed.snapshot_id).to_arrow().to_pydict()
    )
    assert len(reloaded.snapshots()) == len(table.snapshots())
