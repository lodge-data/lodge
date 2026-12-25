"""Folder organization goes through the same governed API for MCP and SDK users."""

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.tests.api.access.oauth_mcp_support import (
    issue_key,
    make_project,
    make_user,
    no_admission_maintenance,  # noqa: F401
)
from backend.tests.api.agent.test_mcp_endpoint import _rpc, _tool_text

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_admission_maintenance")]


def call(client, key, name, **arguments):
    response = _rpc(client, key, "tools/call", {"name": name, "arguments": arguments})
    error, result = _tool_text(response)
    assert not error, result
    return json.loads(result)


def test_folder_tools_obey_approved_scopes_and_project_allowlist(
    client: TestClient, db_session: Session
):
    user = make_user(db_session)
    project = make_project(db_session, user)
    other = make_project(db_session, user)
    reader = issue_key(db_session, user, ["read:library"], [project.id])
    tools = {t["name"] for t in _rpc(client, reader, "tools/list").json()["result"]["tools"]}
    assert {"get_folder", "get_my_files", "list_folder_children", "list_tree_level"} <= tools
    assert not {"create_folder", "rename_folder", "move_items", "preview_move"} & tools
    root = call(client, reader, "get_folder", project_id=str(project.id), folder_id="root")
    assert root["is_root"]
    denied = client.get(
        f"/api/projects/{other.id}/library/folders/root",
        headers={"Authorization": f"Bearer {reader}"},
    )
    assert denied.status_code == 404
    denied = client.post(
        f"/api/projects/{project.id}/library/folders",
        json={"name": "Forbidden"},
        headers={"Authorization": f"Bearer {reader}"},
    )
    assert denied.status_code == 403


def test_mcp_creates_in_folder_and_preserves_ids_when_moving(
    client: TestClient, db_session: Session, monkeypatch
):
    import backend.api.workspaces.app as app_routes

    create = app_routes.create_app_workspace

    def create_with_commit_triggers(session, **kwargs):
        row = create(session, **kwargs)
        # The fixture keeps an outer transaction open. Fire deferred placement
        # under the real request context, as the production commit does.
        session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
        session.execute(text("SET CONSTRAINTS ALL DEFERRED"))
        return row

    monkeypatch.setattr(app_routes, "create_app_workspace", create_with_commit_triggers)
    user = make_user(db_session)
    project = make_project(db_session, user)
    key = issue_key(
        db_session, user, ["read:library", "write:library", "read:apps", "write:apps"], [project.id]
    )
    pid = str(project.id)
    folder = call(client, key, "create_folder", project_id=pid, body={"name": "Apps"})
    target = call(client, key, "create_folder", project_id=pid, body={"name": "Operations"})
    app = call(
        client,
        key,
        "create_app_workspace",
        body={"project_id": pid, "name": "Team app"},
        x_lodge_library_folder=folder["id"],
    )
    page = call(client, key, "list_folder_children", project_id=pid, folder_id=folder["id"])
    assert [(x["type"], x["id"]) for x in page["items"]] == [("app_workspace", app["id"])]
    body = {"items": [{"type": "app_workspace", "id": app["id"]}], "destination_id": target["id"]}
    preview = call(client, key, "preview_move", project_id=pid, body=body)
    assert preview["access_changed_count"] == preview["leaving_my_files_count"] == 0
    moved = call(client, key, "move_items", project_id=pid, body=body)
    assert moved["moved"] == [
        {"type": "app_workspace", "id": app["id"], "from_folder_id": folder["id"]}
    ]
    page = call(client, key, "list_folder_children", project_id=pid, folder_id=target["id"])
    assert page["items"][0]["id"] == app["id"]
