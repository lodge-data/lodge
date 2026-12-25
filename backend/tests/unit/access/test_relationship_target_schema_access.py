"""Relationship target schema reads respect the caller's snapshot access."""

from types import SimpleNamespace
from uuid import uuid4

import pyarrow as pa
import pytest

from backend.core.tables.access.governor import ReadGovernor
from backend.core.tables.access.scope import TableAccessScope
from backend.core.tables.iceberg import reader as iceberg_reader
from backend.modules.ontology.tabular_mapping.materialization.target_schema import (
    target_snapshot_schema,
)


@pytest.mark.parametrize("hidden", ["id", "secret"])
def test_restricted_target_schema_is_rejected_before_iceberg_read(monkeypatch, hidden):
    tenant_id, project_id, table_id, transaction_id = (uuid4() for _ in range(4))
    table = SimpleNamespace(
        id=table_id,
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=None,
        live_transaction_id=transaction_id,
        columns=[{"name": "id", "type": "TEXT"}, {"name": "secret", "type": "TEXT"}],
    )
    transaction = SimpleNamespace(
        datatable_id=table_id,
        tenant_id=tenant_id,
        project_branch_id=None,
        iceberg_snapshot_id=123,
    )
    session = SimpleNamespace(get=lambda _model, identifier: transaction)
    governor = ReadGovernor(TableAccessScope.viewer([]), frozenset([hidden]))
    calls = []

    def for_snapshot(actual_session, datatable, actual_transaction_id):
        calls.append((actual_session, datatable.id, actual_transaction_id))
        return governor

    def read(**kwargs):
        pytest.fail("restricted schema must not be read")

    monkeypatch.setattr(ReadGovernor, "for_snapshot", for_snapshot)
    monkeypatch.setattr(iceberg_reader, "iceberg_arrow_batch_reader", read)
    with pytest.raises(PermissionError, match="target schema contains restricted columns"):
        target_snapshot_schema(session, table, None, check=lambda: None, current_source=True)
    assert calls == [(session, table_id, transaction_id)]


def test_authorized_snapshot_uses_the_caller_governor(monkeypatch):
    tenant_id, project_id, table_id, transaction_id = (uuid4() for _ in range(4))
    table = SimpleNamespace(
        id=table_id,
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=None,
        live_transaction_id=transaction_id,
        columns=[{"name": "id", "type": "TEXT"}],
    )
    transaction = SimpleNamespace(
        datatable_id=table_id,
        tenant_id=tenant_id,
        project_branch_id=None,
        iceberg_snapshot_id=123,
    )
    session = SimpleNamespace(get=lambda _model, identifier: transaction)
    governor = ReadGovernor(TableAccessScope.viewer([]), frozenset())
    monkeypatch.setattr(ReadGovernor, "for_snapshot", lambda *args: governor)
    calls = []

    def read(**kwargs):
        calls.append(kwargs)
        return pa.RecordBatchReader.from_batches(pa.schema([("id", pa.int64())]), [])

    monkeypatch.setattr(iceberg_reader, "iceberg_arrow_batch_reader", read)
    schema = target_snapshot_schema(session, table, None, check=lambda: None, current_source=True)
    assert schema.field("id").type == pa.int64()
    assert calls[0]["governor"] is governor
    assert calls[0]["snapshot_id"] == 123
    assert calls[0]["row_cap"] == 0
