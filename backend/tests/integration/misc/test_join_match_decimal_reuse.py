"""A published decimal join-match ledger is reused and restores the numeric type.

Ledger reuse runs only on the system worker's owner connection: the prepared
match table holds raw identity values under row security, so a runtime-role
caller rebuilds instead (``join_match_resume``). This module therefore runs on
the worker's owner session.
"""

from decimal import Decimal

import pyarrow as pa
import pytest

from backend.models.knowledge.entities import Entity
from backend.models.tables.tabular_ontology import EntityTabularContribution
from backend.modules.ontology.tabular_mapping.materialization.keys import _row_key
from backend.tests.support.worker_scratch import db_session as db_session

pytestmark = pytest.mark.integration


def test_decimal_join_ledger_reuse_restores_numeric_type(
    db_session, project, monkeypatch, tmp_path
):
    from backend.modules.ontology.tabular_mapping.materialization.join_targets import (
        JoinTargetStore,
    )
    from backend.modules.ontology.tabular_mapping.materialization.target_hydration import (
        hydrate_relationship_target_cursors,
    )
    from backend.tests.integration.tabular.test_tabular_join_match_resume import (
        _fixture,
        _prepare,
        _source_rows,
    )

    fixture = _fixture(db_session, project)
    mapping = fixture["target_mapping"]
    from backend.models.tables.data_tables import DataTable

    table = db_session.get(DataTable, mapping.datatable_id)
    table.columns = [{"name": "target_id", "type": "BIGINT"}]
    from backend.core.tables.transactions import change_rows
    from backend.modules.object_storage.local import LocalFilesystemBackend
    from backend.tests.integration.ontology.test_relationship_target_snapshot_types import _snapshot

    storage = LocalFilesystemBackend(tmp_path / "storage")
    monkeypatch.setattr(change_rows, "_get_backend", lambda: storage)
    _snapshot(db_session, table, pa.schema([("target_id", pa.int64())]), storage, tmp_path)
    fixture["join_table"].columns = [
        {"name": "source_id", "type": "TEXT"},
        {"name": "target_id", "type": "DECIMAL(12,2)"},
        {"name": "start", "type": "TEXT"},
        {"name": "end", "type": "TEXT"},
    ]
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="durable_join_target",
        canonical_name="101",
    )
    db_session.add(entity)
    db_session.flush()
    db_session.add(
        EntityTabularContribution(
            tenant_id=project.tenant_id,
            project_id=project.id,
            datatable_id=table.id,
            mapping_id=mapping.id,
            materialization_run_id=fixture["run"].id,
            entity_id=entity.id,
            row_key=_row_key(table.id, {"target_id": 101}),
            identity_values={"target_id": 101},
        )
    )
    db_session.add(table)
    db_session.add(fixture["join_table"])
    db_session.commit()
    calls = []

    def build():
        calls.append(1)
        store = JoinTargetStore({0: fixture["relationship"]})
        join_table = fixture["join_table"]
        store.record_input_snapshot(join_table.id, f"transaction:{join_table.live_transaction_id}")
        store.add_join_rows(
            [0], [{"source_id": "s1", "target_id": Decimal("101.00"), "start": None, "end": None}]
        )
        store.add_source_row(0, {"source_id": "s1"})
        store.build()
        return store

    for attempt in range(2):
        store = _prepare(db_session, fixture, _source_rows(fixture), build)
        try:
            cursor = store.cursor(0)
            hydrate_relationship_target_cursors(
                db_session,
                cursors=[(cursor, mapping)],
                tenant_id=project.tenant_id,
                project_id=project.id,
                source_identity_types=[{"target_id": "DECIMAL(12,2)"}],
            )
            resolved = list(cursor.resolutions(0))
            assert len(resolved) == 1
            assert resolved[0][1].id == entity.id
        finally:
            store.close()
        assert calls == [1], f"attempt {attempt} must reuse the published join ledger"
