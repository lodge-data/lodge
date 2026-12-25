from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.agent.model_inference_tool import InferModelTool
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.spreadsheets import SpreadsheetWorkspace
from backend.modules.permissions import add_member
from backend.tests.support.guest_access import define_dimension, restrict_record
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
from backend.tests.support.isolated_reader_fixtures import (
    reader_redis as reader_redis,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("reader_redis")]

_ENDPOINT = "/api/app-workspaces/capabilities"


def _post(client: TestClient, project: Project, body: dict):
    return client.post(_ENDPOINT, params={"project_id": str(project.id)}, json=body)


def test_app_rejects_oversized_range_before_querying_workbook(
    admin_client: TestClient, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fail(*args, **kwargs):
        pytest.fail("oversized range reached the workbook query tool")

    monkeypatch.setattr("backend.api.workspaces.app_capabilities.call_app_capability", fail)
    response = _post(
        admin_client,
        project,
        {
            "action": "call",
            "name": "query_spreadsheet_workspace",
            "arguments": {"action": "read_range", "range": "A1:Z2000000"},
        },
    )
    assert response.status_code == 422, response.text


@pytest.mark.parametrize("action", ["read_formulas", "read_styles"])
def test_app_rejects_oversized_inspection_page_before_querying_workbook(
    admin_client: TestClient, project: Project, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    def fail(*args, **kwargs):
        pytest.fail("oversized inspection page reached the workbook query tool")

    monkeypatch.setattr("backend.api.workspaces.app_capabilities.call_app_capability", fail)
    response = _post(
        admin_client,
        project,
        {
            "action": "call",
            "name": "query_spreadsheet_workspace",
            "arguments": {"action": action, "input": {"page_size": 10_001}},
        },
    )
    assert response.status_code == 422, response.text


def test_app_returns_422_for_a_reader_byte_limit(
    admin_client: TestClient, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def limited(*args, **kwargs):
        return {
            "error": "Spreadsheet response exceeds its byte budget.",
            "code": "spreadsheet_read_limit",
        }

    monkeypatch.setattr("backend.api.workspaces.app_capabilities.call_app_capability", limited)
    response = _post(
        admin_client,
        project,
        {"action": "call", "name": "query_spreadsheet_workspace", "arguments": {"action": "list"}},
    )
    assert response.status_code == 422, response.text
    assert "byte budget" in response.json()["detail"]


def test_app_discovers_and_describes_the_agent_ontology_capability(
    admin_client: TestClient,
    project: Project,
) -> None:
    listed = _post(admin_client, project, {"action": "capabilities"})
    assert listed.status_code == 200, listed.text
    assert listed.json() == [
        {
            "name": "infer_model",
            "description": (
                "Run a ready Lodge model deployment. The same live-inference budget, "
                "quota, permissions, idempotency, evidence, and cost controls apply."
            ),
            "read_only": False,
        },
        {
            "name": "query_ontology",
            "description": (
                "Query the project's entity records: ingested documents and connected "
                "business systems alike, with their properties and relationships. "
                "Includes operational records (cases, tasks, requests, decisions, "
                "assumptions, and similar process objects), which are the system of "
                "record for their own current status; read that status here rather "
                "than from an uploaded table that models the same objects. "
                "Entity types are project-specific; an empty result lists the types "
                "you can query."
            ),
            "read_only": True,
        },
        {
            "name": "query_spreadsheet_workspace",
            "description": (
                "Read-only access to spreadsheet workspaces. Actions: 'list' returns a page of "
                "project workspaces with id, name, data_source_id and "
                "source_document_id; 'read' returns one workspace's metadata; "
                "'read_state' returns a truncated workbook preview (up to 200 rows "
                "per sheet). Workbook query actions include list_sheets, read_range, "
                "read_sheet_metadata, read_formulas, read_styles, read_charts, "
                "and read_analysis_summary. list_sheets includes used cell bounds and a revision; "
                "pass expected_revision to range reads and verify the revision after paging to "
                "avoid mixing saved workbook versions. For read_formulas and read_styles, "
                "pass page_size (up to 10000) inside input; follow next_offset using offset "
                "inside input and expected_revision from the first response. "
                "For list, follow next_cursor while has_more "
                "is true."
            ),
            "read_only": True,
        },
    ]

    described = _post(
        admin_client,
        project,
        {"action": "describe", "name": "query_ontology"},
    )
    assert described.status_code == 200, described.text
    schema = described.json()
    assert schema["name"] == "query_ontology"
    assert "property_filters" in schema["parameters"]["properties"]
    assert "project_id" not in schema["parameters"]["properties"]

    inference_schema = _post(
        admin_client,
        project,
        {"action": "describe", "name": "infer_model"},
    ).json()
    assert inference_schema["parameters"]["required"] == [
        "deployment_id",
        "idempotency_key",
        "rows",
    ]


def test_app_reads_only_spreadsheets_in_its_captured_project(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    other_project = Project(
        tenant_id=project.tenant_id, name="Other project", owner_id=project.owner_id
    )
    db_session.add(other_project)
    db_session.flush()
    workbook = {
        "sheets": {
            "orders": {
                "id": "orders",
                "name": "Orders",
                "cellData": {"0": {"0": {"v": "Order"}}, "1": {"0": {"v": "JOB-1"}}},
            }
        },
        "sheetOrder": ["orders"],
    }
    own = SpreadsheetWorkspace(
        project_id=project.id, name="Orders", data_source_kind="blank", state_json=workbook
    )
    other = SpreadsheetWorkspace(
        project_id=other_project.id, name="Other", data_source_kind="blank", state_json=workbook
    )
    db_session.add_all([own, other])
    db_session.commit()

    def call(arguments: dict):
        return _post(
            admin_client,
            project,
            {"action": "call", "name": "query_spreadsheet_workspace", "arguments": arguments},
        )

    listing = call({"action": "list"})
    assert listing.status_code == 200, listing.text
    assert str(own.id) in [row["id"] for row in listing.json()["rows"]]
    assert str(other.id) not in [row["id"] for row in listing.json()["rows"]]
    response = call(
        {
            "action": "read_range",
            "workspace_id": str(own.id),
            "sheet_id": "orders",
            "range": "A1:A2",
        }
    )
    assert response.status_code == 200, response.text
    assert response.json()["values"] == [["Order"], ["JOB-1"]]
    denied = call(
        {
            "action": "read_range",
            "workspace_id": str(other.id),
            "sheet_id": "orders",
            "range": "A1:A2",
        }
    )
    assert denied.status_code == 200, denied.text
    assert "not found" in denied.json()["error"]


def test_app_does_not_mistake_a_server_backed_descriptor_for_workbook_data(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    workspace = SpreadsheetWorkspace(
        project_id=project.id,
        name="Large source",
        data_source_kind="blank",
        state_json={"custom": {"lodge": {"view_mode": "server_backed"}}, "sheets": {}},
    )
    db_session.add(workspace)
    db_session.commit()
    for arguments in (
        {"action": "read_state", "workspace_id": str(workspace.id)},
        {
            "action": "read_range",
            "workspace_id": str(workspace.id),
            "sheet_id": "orders",
            "range": "A1:A2",
        },
    ):
        response = _post(
            admin_client,
            project,
            {"action": "call", "name": "query_spreadsheet_workspace", "arguments": arguments},
        )
        assert response.status_code == 200, response.text
        assert "server-backed" in response.json()["error"]


def test_app_workbook_reader_enforces_record_restrictions(
    user_client: TestClient,
    normal_user: User,
    db_session: Session,
    project: Project,
) -> None:
    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    workspace = SpreadsheetWorkspace(
        project_id=project.id, name="Restricted", data_source_kind="blank", state_json={}
    )
    db_session.add(workspace)
    db_session.flush()
    workspace_uuid = workspace.id
    workspace_id = str(workspace_uuid)
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_record(db_session, defined, "spreadsheet_workspaces", workspace_uuid, "staff")
    db_session.commit()

    listing = _post(
        user_client,
        project,
        {"action": "call", "name": "query_spreadsheet_workspace", "arguments": {"action": "list"}},
    )
    assert listing.status_code == 200, listing.text
    assert workspace_id not in [row["id"] for row in listing.json()["rows"]]
    read = _post(
        user_client,
        project,
        {
            "action": "call",
            "name": "query_spreadsheet_workspace",
            "arguments": {"action": "read", "workspace_id": workspace_id},
        },
    )
    assert read.status_code == 200, read.text
    assert "not found" in read.json()["error"]


def test_app_calls_the_real_agent_ontology_tool_in_captured_project_scope(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    db_session.add(
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="athlete",
            canonical_name="Jordan Example",
            properties={"position": "guard"},
        )
    )
    db_session.commit()

    response = _post(
        admin_client,
        project,
        {
            "action": "call",
            "name": "query_ontology",
            "arguments": {"entity_type": "athlete", "name_query": "Jordan"},
        },
    )

    assert response.status_code == 200, response.text
    result = response.json()
    assert result["total"] == 1
    assert result["entities"][0]["name"] == "Jordan Example"
    assert result["entities"][0]["properties"]["position"] == "guard"


def test_app_capability_broker_rejects_unknown_tools(
    admin_client: TestClient,
    project: Project,
) -> None:
    unknown = _post(
        admin_client,
        project,
        {"action": "call", "name": "control_project_branch", "arguments": {}},
    )
    assert unknown.status_code == 404
    assert unknown.json()["detail"] == ("App capability not found: control_project_branch")


def test_app_calls_model_inference_as_an_explicit_mutating_capability(
    admin_client: TestClient,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed: dict = {}

    async def fake_execute(_self, arguments: dict) -> dict:
        observed.update(arguments)
        return {"status": "succeeded", "predictions": [{"prediction": "yes"}]}

    monkeypatch.setattr(InferModelTool, "execute", fake_execute)
    response = _post(
        admin_client,
        project,
        {
            "action": "call",
            "name": "infer_model",
            "arguments": {
                "deployment_id": "00000000-0000-4000-8000-000000000001",
                "idempotency_key": "app-request-1",
                "rows": [{"value": 42}],
            },
        },
    )

    assert response.status_code == 200, response.text
    assert response.json()["predictions"] == [{"prediction": "yes"}]
    assert observed["idempotency_key"] == "app-request-1"


def test_app_capability_broker_rejects_non_members(
    user_client: TestClient,
    project: Project,
) -> None:
    forbidden = _post(user_client, project, {"action": "capabilities"})
    assert forbidden.status_code == 404


def test_app_code_cannot_name_a_project_or_list_the_persons_other_projects(
    admin_client: TestClient,
    project: Project,
) -> None:
    described = _post(
        admin_client, project, {"action": "describe", "name": "query_ontology"}
    ).json()
    properties = described["parameters"]["properties"]
    assert "project_id" not in properties
    assert "list_readable_projects" not in properties
    # Reading by id stays: it addresses entities of the captured project.
    assert "entity_ids" in properties

    for hidden in ({"project_id": str(project.id)}, {"list_readable_projects": True}):
        refused = _post(
            admin_client,
            project,
            {"action": "call", "name": "query_ontology", "arguments": hidden},
        )
        assert refused.status_code == 422, refused.text
        assert "does not accept" in refused.json()["detail"]
