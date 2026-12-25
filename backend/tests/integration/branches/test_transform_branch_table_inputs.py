"""Transforms resolve a source's logical table ID in the active branch."""

import uuid

import pytest
from sqlmodel import Session

from backend.core.connectors.sources.tabular_sync import commit_tabular_table
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.transforms.errors import TransformExecutionError
from backend.core.transforms.sql.executor import plan_sql_transform, query_sql_plan
from backend.models.connectors.configs import ConnectorConfig
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform
from backend.modules.project_branches.copy_on_write import record_branch_deletion
from backend.tests.integration.tabular.test_governed_table_reader import access_fixture as access_fixture
from backend.tests.integration.tabular.test_governed_table_reader import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_governed_table_reader import native_storage as native_storage
from backend.tests.integration.tabular.test_governed_table_reader import world as world
from backend.tests.integration.branches.test_table_branch_copy_certificates import _branch
from backend.tests.integration.tabular.test_table_row_rule_backfill import system

pytestmark = pytest.mark.integration


def _transform(w, table_id, project_id=None):
    return Transform(
        tenant_id=w.f.tenant,
        project_id=project_id or w.f.project,
        display_name="Read games",
        kind="sql",
        source_code="SELECT id FROM games ORDER BY id",
        inputs=[{"kind": "datatable", "id": str(table_id), "name": "games"}],
    )


def _read(viewer, transform):
    plan = plan_sql_transform(viewer.session, transform)
    result, _ = query_sql_plan(viewer.session, transform, plan)
    return plan, result.column("id").to_pylist()


def test_sql_transform_reads_branch_working_copy_and_preserves_main(world, monkeypatch):
    w = world
    branch = _branch(w)
    sibling = _branch(w, "Sibling")
    with system(monkeypatch), tenant_scope(w.f.tenant), Session(w.owner_engine) as session:
        connector = ConnectorConfig(
            project_id=w.f.project, tenant_id=w.f.tenant, connector_type="espn",
            display_name="Source", credentials_encrypted="",
        )
        session.add(connector)
        session.flush()
        table = session.get(DataTable, w.table_id)
        table.connector_config_id = connector.id
        table.source_path = "games"
        table.pk_columns = ["id"]
        session.commit()
        session.refresh(connector)
        session.expunge(connector)
    with system(monkeypatch), tenant_scope(w.f.tenant), selected_branch_scope(branch.id):
        output = commit_tabular_table(
            session_factory=lambda: Session(w.owner_engine), connector=connector,
            display_name="games", source_path="games", key_columns=["id"],
            rows=[{"id": 10, "score": 100, "name": "new"}], write_mode="upsert",
            idempotency_scope="branch-transform-input",
        )
    working_id = uuid.UUID(output["id"])
    assert working_id != w.table_id
    transform = _transform(w, w.table_id)
    w.grant(w.f.first)
    with selected_branch_scope(branch.id), w.as_viewer() as viewer:
        _, ids = _read(viewer, transform)
        assert ids == [0, 2, 4, 6, 8, 9, 10]
    w.grant(w.f.first, w.f.second)
    with selected_branch_scope(branch.id), w.as_viewer() as viewer:
        plan, ids = _read(viewer, transform)
        assert plan.resolved_inputs[0].datatable.id == working_id
        assert plan.resolved_inputs[0].input_assets[0].id == working_id
        assert ids == list(range(11))
        with pytest.raises(TransformExecutionError, match="different project"):
            plan_sql_transform(viewer.session, _transform(w, w.table_id, uuid.uuid4()))
    for scope in (None, sibling.id):
        with selected_branch_scope(scope), w.as_viewer() as viewer:
            plan, ids = _read(viewer, transform)
            assert plan.resolved_inputs[0].datatable.id == w.table_id
            assert ids == list(range(10))
            with pytest.raises(TransformExecutionError, match="does not resolve"):
                plan_sql_transform(viewer.session, _transform(w, working_id))


def test_sql_transform_rejects_branch_deleted_source(world, monkeypatch):
    w = world
    branch = _branch(w)
    with system(monkeypatch), tenant_scope(w.f.tenant), selected_branch_scope(branch.id):
        with Session(w.owner_engine) as session:
            table = session.get(DataTable, w.table_id)
            record_branch_deletion(
                session, table, resource_kind="datatable", display_name=table.display_name
            )
            session.commit()
    with selected_branch_scope(branch.id), w.as_viewer() as viewer:
        with pytest.raises(TransformExecutionError, match="does not resolve"):
            plan_sql_transform(viewer.session, _transform(w, w.table_id))
