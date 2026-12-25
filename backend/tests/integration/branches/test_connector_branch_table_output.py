"""A connector must identify the branch table where its rows were committed."""

import json
import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.connectors.sources.tabular_sync import commit_tabular_table
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.core.tables.duckdb import read_datatable_arrow
from backend.models.connectors.configs import ConnectorConfig
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.managed_pipelines.runtime import connector_assets
from backend.modules.managed_pipelines.runtime.connector_assets import job_output_assets
from backend.modules.managed_pipelines.runtime.snapshot_capture import table_evidence
from backend.modules.permissions.data_access.rules import ClassificationRule
from backend.modules.project_branches.copy_on_write import ensure_working_copy
from backend.tests.integration.tabular.test_governed_table_reader import access_fixture as access_fixture
from backend.tests.integration.tabular.test_governed_table_reader import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_governed_table_reader import native_storage as native_storage
from backend.tests.integration.tabular.test_governed_table_reader import world as world
from backend.tests.integration.branches.test_table_branch_copy_certificates import _branch
from backend.tests.integration.tabular.test_table_row_rule_backfill import system

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("mode", ["upsert", "append"])
@pytest.mark.parametrize("copy_connector", [False, True])
def test_branch_sync_reports_committed_table_and_retry_preserves_main(
    world, monkeypatch, mode, copy_connector
):
    w = world
    branch = _branch(w)
    with system(monkeypatch), Session(w.owner_engine) as session:
        connector = ConnectorConfig(
            project_id=w.f.project, tenant_id=w.f.tenant, connector_type="espn",
            display_name="Test source", credentials_encrypted="",
        )
        session.add(connector)
        session.flush()
        table = session.get(DataTable, w.table_id)
        table.connector_config_id = connector.id
        table.source_path = "test-source"
        table.pk_columns = ["id"]
        session.add(table)
        session.commit()
        session.refresh(connector)
        session.expunge(connector)

    if copy_connector:
        with system(monkeypatch), tenant_scope(w.f.tenant), selected_branch_scope(branch.id):
            with Session(w.owner_engine) as session:
                working = ensure_working_copy(
                    session, session.get(ConnectorConfig, connector.id),
                    resource_kind="connector", display_name=connector.display_name,
                )
                session.commit()
                session.refresh(working)
                session.expunge(working)
                working_connector = working
    else:
        working_connector = connector
    args = {
        "session_factory": lambda: Session(w.owner_engine),
        "connector": working_connector,
        "display_name": "games",
        "source_path": "test-source",
        "key_columns": ["id"],
        "rows": [{"id": 10, "score": 100, "name": "k"}],
        "write_mode": mode,
        "idempotency_scope": "job",
    }
    with system(monkeypatch), tenant_scope(w.f.tenant), selected_branch_scope(branch.id):
        first = commit_tabular_table(**args)
        assert first["id"] != str(w.table_id)
        retry = commit_tabular_table(**args)
        assert retry["id"] == first["id"]
        with Session(w.owner_engine) as session:
            table = session.get(DataTable, uuid.UUID(first["id"]))
            assert table is not None and table.project_branch_id == branch.id
            assert table.connector_config_id == connector.id
            assert read_datatable_arrow(session, table).num_rows == 11
            job = IngestionJob(
                id=uuid.uuid4(), project_id=w.f.project, tenant_id=w.f.tenant,
                connector_id=working_connector.id, job_type="connector_sync",
                result_details={"provider": {"tables": [first]}},
            )
            assets = job_output_assets(job, session=session)
            table_assets = [a for a in assets if a.get("asset_kind") == "datatable"]
            assert [a["asset_id"] for a in table_assets] == [first["id"]]
            if copy_connector:
                # A table left by an older sync used the copy's physical ID.
                # It must not be advertised as output of this logical source.
                stale = DataTable(
                    project_id=w.f.project, tenant_id=w.f.tenant, project_branch_id=branch.id,
                    display_name="games", pg_table_name=f"stale_{uuid.uuid4().hex}",
                    connector_config_id=working_connector.id, source_path="test-source",
                )
                session.add(stale)
                session.flush()
            with monkeypatch.context() as patch:
                patch.setattr(
                    connector_assets, "_existing_connector_table_is_readable", lambda *_: True
                )
                assets = job_output_assets(job, session=session)
                assert [a["asset_id"] for a in assets if a.get("asset_kind") == "datatable"] == [
                    first["id"]
                ]
                job.result_details = {}
                assets = job_output_assets(job, session=session)
                assert [a["asset_id"] for a in assets if a.get("asset_kind") == "datatable"] == [
                    first["id"]
                ]
    w.grant(w.f.first, w.f.second)
    with selected_branch_scope(branch.id), w.as_viewer() as viewer:
        project = viewer.session.get(Project, w.f.project)
        table_evidence(
            viewer.session, project, uuid.UUID(w.f.principal.principal_id),
            [{"asset_kind": "datatable", "asset_id": first["id"]}],
        )
    with system(monkeypatch), Session(w.owner_engine) as session:
        main = session.get(DataTable, w.table_id)
        assert main.project_branch_id is None
        assert read_datatable_arrow(session, main).num_rows == 10


def test_new_branch_source_uses_logical_connector_and_reuses_its_table(world, monkeypatch):
    w = world
    branch = _branch(w)
    with system(monkeypatch), tenant_scope(w.f.tenant):
        with Session(w.owner_engine) as session:
            connector = ConnectorConfig(
                project_id=w.f.project, tenant_id=w.f.tenant, connector_type="espn",
                display_name="Source", credentials_encrypted="",
            )
            session.add(connector)
            session.commit()
            logical_id = connector.id
        with selected_branch_scope(branch.id), Session(w.owner_engine) as session:
            working = ensure_working_copy(
                session, session.get(ConnectorConfig, logical_id),
                resource_kind="connector", display_name="Source",
            )
            session.commit()
            session.refresh(working)
            assert working.id != logical_id
            session.expunge(working)
    with system(monkeypatch), tenant_scope(w.f.tenant), selected_branch_scope(branch.id):
        args = dict(
            session_factory=lambda: Session(w.owner_engine), connector=working,
            rows=[{"id": 1}], display_name="teams", source_path="teams", key_columns=["id"],
        )
        first = commit_tabular_table(**args)
        second = commit_tabular_table(**args)
        assert first["id"] == second["id"]
        with Session(w.owner_engine) as session:
            table = session.get(DataTable, uuid.UUID(first["id"]))
            assert table.connector_config_id == logical_id
            assert table.project_branch_id == branch.id


def test_new_branch_table_syncs_under_a_rule_that_classifies_tables(world, monkeypatch):
    """A worker creating a table on a governed branch records it once, as created.

    The table's later snapshot flush offered ``updated`` and the creator's own
    record flipped it back to ``created``. The access guard treats that flip as
    an edit of admitted content and requires authority a sync worker lacks, so
    every connector sync that created a table on such a branch failed.
    """

    w = world
    branch = _branch(w)
    with system(monkeypatch), Session(w.owner_engine) as session:
        rule = ClassificationRule.model_validate(
            {
                "selector": {"asset_kinds": ["datatable"]},
                "scopes": [
                    {
                        "dimension_id": str(w.f.dimension),
                        "values": {"source": "constant", "values": ["first"]},
                    }
                ],
            }
        )
        session.execute(
            text(
                "INSERT INTO access_rules(id,project_id,tenant_id,kind,name,definition,"
                "watch_kinds) VALUES (:id,:p,:tenant,'classification','Source tables',"
                "CAST(:definition AS jsonb),ARRAY['datatable'])"
            ),
            {
                "id": uuid.uuid4(),
                "p": w.f.project,
                "tenant": w.f.tenant,
                "definition": json.dumps(rule.model_dump(mode="json")),
            },
        )
        connector = ConnectorConfig(
            project_id=w.f.project,
            tenant_id=w.f.tenant,
            connector_type="espn",
            display_name="Source",
            credentials_encrypted="",
        )
        session.add(connector)
        session.commit()
        session.refresh(connector)
        session.expunge(connector)
    with system(monkeypatch), tenant_scope(w.f.tenant), selected_branch_scope(branch.id):
        result = commit_tabular_table(
            session_factory=lambda: Session(w.owner_engine),
            connector=connector,
            rows=[{"id": 1}],
            display_name="contacts",
            source_path="contacts",
            key_columns=["id"],
        )
    with Session(w.owner_engine) as session:
        change = session.execute(
            text(
                "SELECT change_type FROM project_branch_changes "
                "WHERE branch_id=:branch AND resource_kind='datatable' AND resource_id=:id"
            ),
            {"branch": branch.id, "id": uuid.UUID(result["id"])},
        ).scalar_one()
    assert change == "created"
