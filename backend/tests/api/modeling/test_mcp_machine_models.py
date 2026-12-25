"""External builders can configure machine sources and models within their grants."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.tests.api.access.oauth_mcp_support import (  # noqa: F401
    issue_key,
    make_project,
    make_user,
    no_admission_maintenance,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_admission_maintenance")]


def rpc(client: TestClient, token: str, method: str, params: dict) -> dict:
    response = client.post(
        "/api/mcp",
        headers={"Authorization": f"Bearer {token}"},
        json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params},
    )
    assert response.status_code == 200, response.text
    return response.json()["result"]


def call(client: TestClient, token: str, name: str, arguments: dict) -> tuple[bool, object]:
    result = rpc(client, token, "tools/call", {"name": name, "arguments": arguments})
    text = result["content"][0]["text"]
    return result["isError"], text if result["isError"] else json.loads(text)


def test_machine_tools_keep_scopes_and_project_allowlist(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    project = make_project(db_session, person)
    other = make_project(db_session, person)
    writer = issue_key(db_session, person, ["read:connectors", "write:connectors"], [project.id])
    reader = issue_key(db_session, person, ["read:connectors"], [project.id])
    body = {
        "project_id": str(project.id),
        "connector_type": "machine_telemetry",
        "display_name": "Plant telemetry",
        "config": {},
        "credentials": {},
    }
    error, created = call(client, writer, "create_connector", {"body": body})
    assert not error, created
    ref = {"connector_id": created["id"]}
    error, issued = call(client, writer, "issue_machine_telemetry_token", ref)
    assert not error, issued
    assert issued["token"].startswith("mti_")
    error, endpoint = call(client, reader, "get_machine_telemetry_endpoint", ref)
    assert not error, endpoint
    assert "token" not in endpoint and issued["token"] not in json.dumps(endpoint)
    assert endpoint["health"]["status"] == "waiting"
    error, denied = call(client, reader, "create_connector", {"body": body})
    assert error and denied.startswith("HTTP 403")
    error, denied = call(client, reader, "issue_machine_telemetry_token", ref)
    assert error and denied.startswith("HTTP 403")
    error, denied = call(
        client, writer, "create_connector", {"body": {**body, "project_id": str(other.id)}}
    )
    assert error and denied.startswith("HTTP 404")
    error, renamed = call(
        client, writer, "update_connector", {**ref, "body": {"display_name": "Cell 1"}}
    )
    assert not error and renamed["display_name"] == "Cell 1", renamed
    other_key = issue_key(db_session, person, ["read:connectors"], [other.id])
    error, denied = call(client, other_key, "get_machine_telemetry_endpoint", ref)
    assert error and denied.startswith("HTTP 404")


def test_model_tools_keep_scopes_and_project_allowlist(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    project = make_project(db_session, person)
    other = make_project(db_session, person)
    writer = issue_key(db_session, person, ["read:models", "write:models"], [project.id])
    reader = issue_key(db_session, person, ["read:models"], [project.id])
    body = {"name": "Material movement", "task_type": "video_events"}
    error, model = call(
        client, writer, "create_model", {"project_id": str(project.id), "body": body}
    )
    assert not error, model
    error, read = call(client, reader, "get_model", {"model_id": model["id"]})
    assert not error and read["id"] == model["id"], read
    error, denied = call(
        client, reader, "update_model_asset", {"model_id": model["id"], "body": {"name": "Changed"}}
    )
    assert error and denied.startswith("HTTP 403")
    other_key = issue_key(db_session, person, ["read:models", "write:models"], [other.id])
    error, denied = call(client, other_key, "get_model", {"model_id": model["id"]})
    assert error and denied.startswith("HTTP 404")
    error, denied = call(
        client, writer, "create_model", {"project_id": str(other.id), "body": body}
    )
    assert error and denied.startswith("HTTP 404")
    tools = rpc(client, writer, "tools/list", {})["tools"]
    names = {tool["name"] for tool in tools}
    assert {"create_model", "get_model", "create_run", "cancel_model_run"} <= names
    assert not {"approve_version", "create_release", "register_runner"} & names
    read_names = {tool["name"] for tool in rpc(client, reader, "tools/list", {})["tools"]}
    assert "create_model" not in read_names
    assert "get_model_run" in read_names
