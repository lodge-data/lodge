"""Access editors offer only schema choices in the selected project."""

import pytest

from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.integration


def test_field_options_include_table_columns_and_declared_enum_values(
    admin_client, db_session, project, admin_user
):
    table = DataTable(
        project_id=project.id,
        tenant_id=project.tenant_id,
        display_name="Scores",
        source_path="scores.csv",
        pg_table_name="dt_schema_choices",
        columns=[{"name": "score", "type": "number"}, {"name": "athlete_id", "type": "string"}],
    )
    prop = OntologyPropertyDefinition(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="team",
        display_name="Team",
        value_type="enum",
        enum_values=["Home", "Away"],
        created_by=admin_user.id,
    )
    other = Project(tenant_id=project.tenant_id, name="Other project", owner_id=admin_user.id)
    db_session.add(other)
    db_session.flush()
    db_session.add(
        DataTable(
            project_id=other.id,
            tenant_id=other.tenant_id,
            display_name="Other table",
            source_path="other.csv",
            pg_table_name="dt_other_choices",
            columns=[{"name": "other_project_property", "type": "string"}],
        )
    )
    db_session.add(table)
    db_session.add(prop)
    db_session.commit()
    response = admin_client.get(
        f"/api/admin/access/projects/{project.id}/options",
        headers={"X-Tenant-Id": str(project.tenant_id)},
    )
    assert response.status_code == 200, response.text
    options = {item["id"]: item for item in response.json()["field_options"]["properties"]}
    assert "other_project_property" not in options
    assert options["score"]["name"] == "score"
    assert options["athlete_id"]["values"] == []
    assert options["team"]["values"] == ["Home", "Away"]
    capabilities = {item["key"]: item for item in response.json()["capabilities"]}
    assert capabilities["project.member.manage"]["id"] == "project.member.manage"
    assert capabilities["project.member.manage"]["name"]
