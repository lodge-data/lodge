"""Source locators must not reveal rows or columns a reader cannot see."""

import json
from contextlib import nullcontext

import pytest
from sqlalchemy import text
from sqlmodel import Session

import backend.api.tables.preview.preview as preview
from backend.core.auth.base import AuthUser
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.tests.integration.tabular.test_governed_table_reader import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_governed_table_reader import native_storage as native_storage
from backend.tests.integration.tabular.test_governed_table_reader import world as world
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("hidden", ["row", "column"])
def test_locator_does_not_disclose_hidden_contribution(world, monkeypatch, hidden):
    world.grant(world.f.first)
    with Session(world.owner_engine) as session:
        mapping = TabularOntologyMapping(
            tenant_id=world.f.tenant,
            project_id=world.f.project,
            datatable_id=world.table_id,
            name="source",
            schema_fingerprint="source",
        )
        session.add(mapping)
        session.flush()
        run = TabularOntologyMaterializationRun(
            tenant_id=world.f.tenant,
            project_id=world.f.project,
            datatable_id=world.table_id,
            mapping_id=mapping.id,
            status="completed",
            schema_fingerprint="source",
        )
        session.add(run)
        session.flush()
        session.add(
            EntityTabularContribution(
                tenant_id=world.f.tenant,
                project_id=world.f.project,
                datatable_id=world.table_id,
                mapping_id=mapping.id,
                materialization_run_id=run.id,
                row_key="hidden-source",
                identity_values={"name": "b" if hidden == "row" else "a"},
                source_columns={
                    "name": "b" if hidden == "row" else "a",
                    "id": 1 if hidden == "row" else 0,
                },
            )
        )
        if hidden == "column":
            session.execute(
                text(
                    "INSERT INTO access_column_requirements(tenant_id, project_id, datatable_id, "
                    "column_name, access_tuple_id) VALUES "
                    "(:tenant, :project, :table, 'name', :required)"
                ),
                {
                    "tenant": world.f.tenant,
                    "project": world.f.project,
                    "table": world.table_id,
                    "required": world.second,
                },
            )
        session.commit()
    user = AuthUser(
        user_id=world.f.principal.principal_id,
        email="reader@example.test",
        display_name="Reader",
        tenant_id=world.f.tenant,
    )
    with world.as_viewer() as viewer:
        monkeypatch.setattr(preview, "get_session", lambda: nullcontext(viewer.session))
        result = preview.preview_table(
            world.table_id,
            project_id=None,
            limit=20,
            offset=0,
            branch=None,
            as_of_transaction=None,
            locator=json.dumps({"row_key": "hidden-source"}),
            user=user,
        )
    assert result["rows"] == []
    world.grant(world.f.first, world.f.second)
    with world.as_viewer() as viewer:
        monkeypatch.setattr(preview, "get_session", lambda: nullcontext(viewer.session))
        result = preview.preview_table(
            world.table_id,
            project_id=None,
            limit=20,
            offset=0,
            branch=None,
            as_of_transaction=None,
            locator=json.dumps({"row_key": "hidden-source"}),
            user=user,
        )
    assert [row["name"] for row in result["rows"]] == ["b" if hidden == "row" else "a"]
