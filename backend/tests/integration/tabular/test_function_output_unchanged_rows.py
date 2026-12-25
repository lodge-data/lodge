"""A pipeline function that rewrites the same rows keeps its table's current snapshot."""

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlmodel import col, func, select

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.assets.materializations import AssetMaterialization
from backend.models.automation import Function
from backend.models.pipelines import ManagedPipelineRun
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.tables.data_tables import DataTable
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.managed_pipelines.function_materialize import _materialize_inline_outputs
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.tests.integration.pipelines.test_pipeline_artifact_floors import _prepared, _start_step
from backend.tests.support.guest_access import owner_role

pytestmark = pytest.mark.integration

ROWS = [{"key": "a", "label": 1}, {"key": "b", "label": None}]


@pytest.fixture(autouse=True)
def table_storage(monkeypatch, tmp_path):
    storage = LocalFilesystemBackend(tmp_path)
    monkeypatch.setattr("backend.core.tables.storage.parquet._get_backend", lambda: storage)


def _produce(session, project, function, node, rows):
    manifest = _materialize_inline_outputs(
        session,
        project,
        function,
        SimpleNamespace(node_type="function_run"),
        node,
        {"outputs": [{"asset_kind": "datatable", "display_name": "Labels", "rows": rows}]},
    )
    node.output_assets = manifest["outputs"]
    node.status = "succeeded"
    node.completed_at = datetime.now(timezone.utc)
    session.add(node)
    session.commit()
    return uuid.UUID(manifest["outputs"][0]["asset_id"])


def _next_run(session, project, source, previous, definition_node, upstream):
    """A later run of the same step, whose own upstream step read the same source."""
    run = session.get(ManagedPipelineRun, previous.run_id)
    copied = {"id", "created_at", "updated_at", "run_key", "input_fingerprints"}
    again = ManagedPipelineRun(
        **run.model_dump(exclude=copied), run_key=f"again-{uuid.uuid4()}", input_fingerprints={}
    )
    session.add(again)
    session.flush()
    query = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=again.id,
        definition_id=upstream.definition_id,
        node_key=upstream.node_key,
        node_type=upstream.node_type,
        status="succeeded",
        output_assets=upstream.output_assets,
    )
    node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        project_id=project.id,
        run_id=again.id,
        definition_id=previous.definition_id,
        node_key=previous.node_key,
        node_type=previous.node_type,
        status="running",
    )
    session.add_all([query, node])
    session.flush()
    nodes = {upstream.node_key: query, node.node_key: node}
    _start_step(session, project, source, node, definition_node, nodes)
    return node


def test_identical_rows_keep_the_snapshot_and_still_record_the_write(db_session, project):
    actor = AccessPrincipal("user", str(project.owner_id))
    with tenant_scope(project.tenant_id), principal_scope(actor):
        source, first, definition_node, nodes, *_access = _prepared(db_session, project, "read")
        function = Function(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="Labels",
            source_code="def run(context):\n    return {'outputs': []}\n",
            created_by=project.owner_id,
        )
        db_session.add(function)
        db_session.flush()

        def transactions(table_id):
            return db_session.scalar(
                select(func.count())
                .select_from(DataTableTransaction)
                .where(col(DataTableTransaction.datatable_id) == table_id)
            )

        table_id = _produce(db_session, project, function, first, ROWS)
        head = db_session.get(DataTable, table_id).live_transaction_id

        second = _next_run(db_session, project, source, first, definition_node, nodes["query"])
        assert _produce(db_session, project, function, second, ROWS) == table_id
        db_session.expire_all()
        assert db_session.get(DataTable, table_id).live_transaction_id == head
        assert transactions(table_id) == 1

        third = _next_run(db_session, project, source, second, definition_node, nodes["query"])
        changed = [*ROWS[:1], {"key": "b", "label": 2}]
        assert _produce(db_session, project, function, third, changed) == table_id
        db_session.expire_all()
        assert db_session.get(DataTable, table_id).live_transaction_id != head
        assert transactions(table_id) == 2

        # Other pipelines can be triggered by each run, so each is an event on the table.
        events = db_session.scalars(
            select(AssetMaterialization)
            .where(col(AssetMaterialization.asset_id) == table_id)
            .order_by(col(AssetMaterialization.emitted_at))
        ).all()
        current = db_session.get(DataTable, table_id).live_transaction_id
        assert [event.metadata_json["transaction_id"] for event in events] == [
            str(head),
            str(head),
            str(current),
        ]

        # Every run, the unchanged one included, left its own access receipt on the table.
        with owner_role(db_session):
            receipts = db_session.scalars(
                text(
                    "SELECT e.node_id FROM access_requirement_contributions c "
                    "JOIN lodge_private.pipeline_snapshot_evidence e ON e.id=c.source_id "
                    "WHERE c.target_kind='datatable' AND c.target_id=:table"
                ),
                {"table": table_id},
            ).all()
        assert set(receipts) == {first.id, second.id, third.id}
