"""Source locators emit identity values only from currently visible source rows."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.tests.conftest import _token_for
from backend.tests.integration.tabular.test_governed_table_reader import World
from backend.tests.integration.tabular.test_governed_table_reader import access_fixture as access_fixture
from backend.tests.integration.tabular.test_governed_table_reader import iceberg_catalog as iceberg_catalog
from backend.tests.integration.tabular.test_governed_table_reader import native_storage as native_storage
from backend.tests.integration.tabular.test_governed_table_reader import world as world

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("hidden", ["row", "column"])
def test_source_locator_does_not_return_withheld_identity_values(
    world: World, client: TestClient, monkeypatch: pytest.MonkeyPatch, hidden: str
) -> None:
    w = world
    w.grant(w.f.first)
    identity = {"name": "b" if hidden == "row" else "a"}
    with Session(w.owner_engine) as owner:
        mapping = TabularOntologyMapping(
            tenant_id=w.f.tenant,
            project_id=w.f.project,
            datatable_id=w.table_id,
            name="Governed identity source",
            schema_fingerprint="source",
        )
        owner.add(mapping)
        owner.flush()
        run = TabularOntologyMaterializationRun(
            tenant_id=w.f.tenant,
            project_id=w.f.project,
            datatable_id=w.table_id,
            mapping_id=mapping.id,
            status="completed",
            schema_fingerprint="source",
        )
        owner.add(run)
        owner.flush()
        owner.add(
            EntityTabularContribution(
                tenant_id=w.f.tenant,
                project_id=w.f.project,
                datatable_id=w.table_id,
                mapping_id=mapping.id,
                materialization_run_id=run.id,
                row_key="source-identity-group",
                identity_values=identity,
            )
        )
        if hidden == "column":
            owner.execute(
                text(
                    "INSERT INTO access_column_requirements(tenant_id,project_id,datatable_id,"
                    "column_name,access_tuple_id) VALUES(:t,:p,:table,'name',:required)"
                ),
                {"t": w.f.tenant, "p": w.f.project, "table": w.table_id, "required": w.second},
            )
        owner.commit()
        actor = owner.get(User, w.f.principal.principal_id)
        assert actor is not None
        headers = {"Authorization": "Bearer " + _token_for(actor), "X-Tenant-Id": str(w.f.tenant)}
    monkeypatch.setattr("backend.api.tables.preview.locate.get_session", lambda: Session(w.engine))
    url = f"/api/tables/{w.table_id}/source-row"
    response = client.get(url, params={"row_key": "source-identity-group"}, headers=headers)
    assert response.status_code == 200, response.text
    assert response.json()["matching_rows"] == 0
    assert response.json()["first_row_index"] is None
    assert response.json()["identity"] == {}
    w.grant(w.f.first, w.f.second)
    admitted = client.get(url, params={"row_key": "source-identity-group"}, headers=headers)
    assert admitted.status_code == 200, admitted.text
    assert admitted.json()["identity"] == identity
    assert admitted.json()["matching_rows"] == 1
