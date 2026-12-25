"""Project branch visibility rules for DataTable routes."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable

# Copying a table onto a branch registers its new file from a second
# connection, which has to see the project committed.
from backend.tests.support.isolated_reader_fixtures import (
    db_session as db_session,
)
from backend.tests.support.isolated_reader_fixtures import (
    engine as engine,
)
from backend.tests.support.isolated_reader_fixtures import (
    owner_engine as owner_engine,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_template as reader_database_template,
)
from backend.tests.support.isolated_reader_fixtures import (
    reader_database_url as reader_database_url,
)

pytestmark = pytest.mark.integration


def test_datatable_routes_enforce_project_branch_visibility(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    first_environment = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="First table branch",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    second_environment = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Second table branch",
        clock_at=datetime.now(timezone.utc),
        status="active",
    )
    db_session.add(first_environment)
    db_session.add(second_environment)
    db_session.flush()
    live_table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Live source",
        pg_table_name=f"test_live_{uuid.uuid4().hex[:12]}",
        source_filename="live.csv",
    )
    first_branch_table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=first_environment.id,
        display_name="First branch output",
        pg_table_name=f"test_first_{uuid.uuid4().hex[:12]}",
        source_filename="first.csv",
    )
    second_branch_table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        project_branch_id=second_environment.id,
        display_name="Second branch output",
        pg_table_name=f"test_second_{uuid.uuid4().hex[:12]}",
        source_filename="second.csv",
    )
    live_table_id = live_table.id
    first_branch_table_id = first_branch_table.id
    second_branch_table_id = second_branch_table.id
    db_session.add(live_table)
    db_session.commit()
    with selected_branch_scope(first_environment.id):
        db_session.add(first_branch_table)
        db_session.commit()
    with selected_branch_scope(second_environment.id):
        db_session.add(second_branch_table)
        db_session.commit()

    live_list = admin_client.get(f"/api/tables?project_id={project.id}")
    assert live_list.status_code == 200, live_list.text
    assert {row["id"] for row in live_list.json()} == {str(live_table_id)}
    assert admin_client.get(f"/api/tables/{first_branch_table_id}").status_code == 404
    assert admin_client.delete(f"/api/tables/{first_branch_table_id}").status_code == 404
    scoped_read_paths = (
        "preview",
        "columns/anything/stats",
        "transactions",
        "schema-history",
        "drift",
        "versions",
        "versions/count",
        "branches",
        "checkout",
    )
    for suffix in scoped_read_paths:
        response = admin_client.get(f"/api/tables/{first_branch_table_id}/{suffix}")
        assert response.status_code == 404, (suffix, response.text)

    branch_headers = {"X-Lodge-Branch-Id": str(first_environment.id)}
    branch_list = admin_client.get(
        f"/api/tables?project_id={project.id}",
        headers=branch_headers,
    )
    assert branch_list.status_code == 200, branch_list.text
    assert {row["id"] for row in branch_list.json()} == {
        str(live_table_id),
        str(first_branch_table_id),
    }
    assert (
        admin_client.get(
            f"/api/tables/{first_branch_table_id}",
            headers=branch_headers,
        ).status_code
        == 200
    )
    assert (
        admin_client.get(
            f"/api/tables/{second_branch_table_id}",
            headers=branch_headers,
        ).status_code
        == 404
    )
    for suffix in scoped_read_paths:
        response = admin_client.get(
            f"/api/tables/{second_branch_table_id}/{suffix}",
            headers=branch_headers,
        )
        assert response.status_code == 404, (suffix, response.text)
    live_mutation = admin_client.put(
        f"/api/tables/{live_table_id}/expected-schema",
        headers=branch_headers,
        json={"expected_schema": [{"name": "athlete", "type": "text"}]},
    )
    assert live_mutation.status_code == 200, live_mutation.text
    branch_copy_id = uuid.UUID(live_mutation.json()["id"])
    assert branch_copy_id != live_table_id
    with selected_branch_scope(None):
        main_table = db_session.get(DataTable, live_table_id)
        assert main_table is not None
        assert main_table.expected_schema is None
    with selected_branch_scope(first_environment.id):
        branch_copy = db_session.get(DataTable, branch_copy_id)
        assert branch_copy is not None
        assert branch_copy.expected_schema == [{"name": "athlete", "type": "text"}]
