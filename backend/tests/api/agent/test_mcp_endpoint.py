"""The remote MCP endpoint: transport, authentication, tools generated from the contract."""

from __future__ import annotations

import json
import uuid
from typing import Any
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.api.oauth.grants import revoke_grant
from backend.config import settings
from backend.models.access.oauth import OAuthGrant
from backend.tests.api.access.oauth_mcp_support import (  # noqa: F401 - fixture import
    ORIGIN,
    connect,
    issue_key,
    make_project,
    make_user,
    no_admission_maintenance,
    session_headers,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_admission_maintenance")]

_READ_ONLY = ["read:projects", "read:documents", "read:entities"]


@pytest.fixture(autouse=True)
def _public_origin(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "frontend_url", ORIGIN)


def _rpc(
    client: TestClient, token: str, method: str, params: Any = None, *, rid: int = 1, **headers: str
):
    message: dict[str, Any] = {"jsonrpc": "2.0", "id": rid, "method": method}
    if params is not None:
        message["params"] = params
    return client.post(
        "/api/mcp",
        json=message,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json, text/event-stream",
            **headers,
        },
    )


def _tool_text(response) -> tuple[bool, str]:
    result = response.json()["result"]
    return result["isError"], result["content"][0]["text"]


def test_unauthenticated_requests_get_the_oauth_challenge(
    client: TestClient, db_session: Session
) -> None:
    anonymous = client.post("/api/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "ping"})
    assert anonymous.status_code == 401
    challenge = anonymous.headers["www-authenticate"]
    assert f'resource_metadata="{ORIGIN}/.well-known/oauth-protected-resource/api/mcp"' in challenge
    person = make_user(db_session)
    session_jwt = session_headers(person)["Authorization"].split(" ", 1)[1]
    assert _rpc(client, session_jwt, "ping").status_code == 401
    bogus = _rpc(client, "exk_" + "0" * 48, "ping")
    assert bogus.status_code == 401
    assert 'error="invalid_token"' in bogus.headers["www-authenticate"]


def test_transport_rules(client: TestClient, db_session: Session) -> None:
    person = make_user(db_session)
    key = issue_key(db_session, person, _READ_ONLY)
    assert client.get("/api/mcp").status_code == 405
    assert client.delete("/api/mcp").status_code == 405
    foreign = _rpc(client, key, "ping", Origin="https://evil.example")
    assert foreign.status_code == 403
    same_site = _rpc(client, key, "ping", Origin=ORIGIN)
    assert same_site.status_code == 200
    unsupported = _rpc(client, key, "ping", **{"MCP-Protocol-Version": "1999-01-01"})
    assert unsupported.status_code == 400
    batch = client.post(
        "/api/mcp",
        json=[{"jsonrpc": "2.0", "id": 1, "method": "ping"}],
        headers={"Authorization": f"Bearer {key}"},
    )
    assert batch.status_code == 400
    notification = client.post(
        "/api/mcp",
        json={"jsonrpc": "2.0", "method": "notifications/initialized"},
        headers={"Authorization": f"Bearer {key}"},
    )
    assert notification.status_code == 202 and notification.content == b""
    discover = _rpc(client, key, "server/discover")
    assert discover.json()["error"]["code"] == -32601


def test_initialize_negotiates_a_handshake_version(client: TestClient, db_session: Session) -> None:
    person = make_user(db_session)
    project = make_project(db_session, person)
    key = issue_key(db_session, person, _READ_ONLY, [project.id])
    for offered, expected in (("2025-06-18", "2025-06-18"), ("2099-01-01", "2025-11-25")):
        result = _rpc(
            client,
            key,
            "initialize",
            {
                "protocolVersion": offered,
                "capabilities": {},
                "clientInfo": {"name": "t", "version": "1"},
            },
        ).json()["result"]
        assert result["protocolVersion"] == expected
        assert result["serverInfo"]["name"] == "lodge"
        assert set(result["capabilities"]) == {"tools", "prompts", "resources"}
        assert str(project.id) in result["instructions"]


def test_tools_are_listed_by_the_key_scopes(client: TestClient, db_session: Session) -> None:
    person = make_user(db_session)
    reader = issue_key(db_session, person, ["read:projects"])
    writer = issue_key(db_session, person, ["read:projects", "write:documents"])
    read_names = {t["name"] for t in _rpc(client, reader, "tools/list").json()["result"]["tools"]}
    write_names = {t["name"] for t in _rpc(client, writer, "tools/list").json()["result"]["tools"]}
    assert "list_my_projects" in read_names
    assert "upload_file_asset" not in read_names
    assert "upload_file_asset" in write_names
    tool = next(
        t
        for t in _rpc(client, reader, "tools/list").json()["result"]["tools"]
        if t["name"] == "list_my_projects"
    )
    assert tool["annotations"]["readOnlyHint"] is True
    assert tool["inputSchema"]["type"] == "object"
    listed = _rpc(client, reader, "tools/list").json()["result"]["tools"]
    assert all(t["securitySchemes"][0]["type"] == "oauth2" for t in listed)
    assert all(t["_meta"]["securitySchemes"] == t["securitySchemes"] for t in listed)


def test_tool_calls_run_the_real_route_inside_the_key_project_allowlist(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    allowed = make_project(db_session, person)
    other = make_project(db_session, person)
    key = issue_key(db_session, person, _READ_ONLY, [allowed.id])
    listed = _rpc(client, key, "tools/call", {"name": "list_my_projects", "arguments": {}})
    is_error, text = _tool_text(listed)
    assert not is_error
    names = {row["name"] for row in json.loads(text)}
    assert allowed.name in names and other.name not in names

    blocked = _rpc(
        client,
        key,
        "tools/call",
        {"name": "get_effective_ontology", "arguments": {"project_id": str(other.id)}},
    )
    is_error, text = _tool_text(blocked)
    assert is_error and text.startswith("HTTP 404")


def test_tool_calls_keep_the_route_scope_check(client: TestClient, db_session: Session) -> None:
    person = make_user(db_session)
    project = make_project(db_session, person)
    key = issue_key(db_session, person, ["read:projects"], [project.id])
    response = _rpc(
        client,
        key,
        "tools/call",
        {"name": "get_effective_ontology", "arguments": {"project_id": str(project.id)}},
    )
    is_error, text = _tool_text(response)
    assert is_error and text.startswith("HTTP 403") and "read:entities" in text


def test_tool_argument_and_name_errors(client: TestClient, db_session: Session) -> None:
    person = make_user(db_session)
    key = issue_key(db_session, person, _READ_ONLY)
    unknown_tool = _rpc(client, key, "tools/call", {"name": "drop_database", "arguments": {}})
    assert unknown_tool.json()["error"]["code"] == -32602
    extra = _rpc(client, key, "tools/call", {"name": "list_my_projects", "arguments": {"x": 1}})
    assert _tool_text(extra) == (True, "Unknown arguments: x")
    missing = _rpc(client, key, "tools/call", {"name": "get_effective_ontology", "arguments": {}})
    assert _tool_text(missing) == (True, "project_id is required")
    smuggled = _rpc(
        client,
        key,
        "tools/call",
        {"name": "list_my_projects", "arguments": {"lodge_branch_id": "x\r\nX-Tenant-Id: y"}},
    )
    assert _tool_text(smuggled) == (True, "lodge_branch_id must be a branch id (UUID)")


def test_revoked_key_on_a_tool_call_asks_the_client_to_reauthenticate(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    project = make_project(db_session, person)
    tokens = connect(client, person, project)
    grant = db_session.exec(select(OAuthGrant).where(OAuthGrant.user_id == person.id)).one()
    revoke_grant(db_session, grant, reason="client_revoked", actor_id=person.id)
    db_session.commit()
    response = _rpc(
        client, tokens["access_token"], "tools/call", {"name": "list_my_projects", "arguments": {}}
    )
    assert response.status_code == 401
    assert "resource_metadata" in response.headers["www-authenticate"]


def test_oauth_access_token_drives_the_mcp_endpoint(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    project = make_project(db_session, person)
    tokens = connect(client, person, project, scopes=["read:projects"])
    names = {
        t["name"]
        for t in _rpc(client, tokens["access_token"], "tools/list").json()["result"]["tools"]
    }
    assert "list_my_projects" in names and "get_effective_ontology" not in names
    is_error, text = _tool_text(
        _rpc(client, tokens["access_token"], "tools/call", {"name": "list_my_projects"})
    )
    assert not is_error and project.name in text


def test_operating_instructions_prompt_and_resource(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    key = issue_key(db_session, person, _READ_ONLY)
    listed = {p["name"] for p in _rpc(client, key, "prompts/list").json()["result"]["prompts"]}
    assert listed == {"lodge_operating_instructions"}
    prompt = _rpc(client, key, "prompts/get", {"name": "lodge_operating_instructions"}).json()
    text = prompt["result"]["messages"][0]["content"]["text"]
    assert "Lodge" in text and len(text) > 1000
    resource = _rpc(client, key, "resources/read", {"uri": "lodge://docs/coding-agent-prompt"})
    assert resource.json()["result"]["contents"][0]["text"] == text
    unknown = _rpc(client, key, "prompts/get", {"name": "nope"})
    assert unknown.json()["error"]["code"] == -32602


def test_operating_instructions_are_a_tool_for_chat_clients(
    client: TestClient, db_session: Session
) -> None:
    # Claude.ai and ChatGPT expose MCP tools to the model but not prompts or
    # resources, so the instructions the server points to must be a tool.
    person = make_user(db_session)
    key = issue_key(db_session, person, _READ_ONLY)
    init = _rpc(client, key, "initialize", {"protocolVersion": "2025-11-25"}).json()
    assert "get_lodge_instructions" in init["result"]["instructions"]
    tools = _rpc(client, key, "tools/list").json()["result"]["tools"]
    assert tools[0]["name"] == "get_lodge_instructions"
    is_error, text = _tool_text(_rpc(client, key, "tools/call", {"name": "get_lodge_instructions"}))
    prompt = _rpc(client, key, "prompts/get", {"name": "lodge_operating_instructions"}).json()
    assert not is_error and text == prompt["result"]["messages"][0]["content"]["text"]


_SETUP_SCOPES = ["read:projects", "read:input_requests", "write:input_requests"]


def test_guided_setup_routes_are_tools_and_the_setup_prompt_reads_them(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    project = make_project(db_session, person)
    key = issue_key(db_session, person, _SETUP_SCOPES, [project.id])
    tools = {t["name"] for t in _rpc(client, key, "tools/list").json()["result"]["tools"]}
    assert {"get_project_setup", "create_input_request", "list_input_requests"} <= tools

    is_error, text = _tool_text(
        _rpc(
            client,
            key,
            "tools/call",
            {"name": "get_project_setup", "arguments": {"project_id": str(project.id)}},
        )
    )
    assert not is_error
    assert json.loads(text)["project_id"] == str(project.id)

    prompts = {p["name"] for p in _rpc(client, key, "prompts/list").json()["result"]["prompts"]}
    assert "lodge_project_setup" in prompts
    prompt = _rpc(
        client,
        key,
        "prompts/get",
        {"name": "lodge_project_setup", "arguments": {"project_id": str(project.id)}},
    )
    message = prompt.json()["result"]["messages"][0]["content"]["text"]
    assert str(project.id) in message and "create_input_request" in message
    uri = f"lodge://projects/{project.id}/setup"
    resources = _rpc(client, key, "resources/list").json()["result"]["resources"]
    assert uri in {r["uri"] for r in resources}
    read = _rpc(client, key, "resources/read", {"uri": uri}).json()["result"]["contents"][0]
    assert json.loads(read["text"])["project_id"] == str(project.id)


def test_a_decision_card_created_through_mcp_records_the_mcp_channel(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    project = make_project(db_session, person)
    key = issue_key(db_session, person, _SETUP_SCOPES, [project.id])
    created = _rpc(
        client,
        key,
        "tools/call",
        {
            "name": "create_input_request",
            "arguments": {
                "project_id": str(project.id),
                "body": {"kind": "confirm", "title": "Use the plant floor sheet?"},
            },
        },
    )
    is_error, text = _tool_text(created)
    assert not is_error, text
    assert json.loads(text)["requested_via"] == "mcp"
    direct = client.post(
        f"/api/projects/{project.id}/input-requests",
        json={"kind": "confirm", "title": "Direct key call"},
        headers={"Authorization": f"Bearer {key}"},
    )
    assert direct.status_code in (200, 201), direct.text
    assert direct.json()["requested_via"] == "api_key"


def test_mcp_returns_direct_connection_link(client: TestClient, db_session: Session) -> None:
    person = make_user(db_session)
    project = make_project(db_session, person)
    key = issue_key(db_session, person, ["read:projects", "read:connectors"], [project.id])
    is_error, text = _tool_text(
        _rpc(
            client,
            key,
            "tools/call",
            {
                "name": "get_connection_link",
                "arguments": {"project_id": str(project.id), "connector_type": "coingecko"},
            },
        )
    )
    assert not is_error, text
    url = urlsplit(json.loads(text)["url"])
    assert f"{url.scheme}://{url.netloc}" == ORIGIN
    assert url.path == f"/projects/{project.id}/research"
    assert parse_qs(url.query) == {
        "agent": ["closed"],
        "page": [f"/projects/{project.id}/connections?type=coingecko"],
    }
    is_error, _ = _tool_text(
        _rpc(
            client,
            key,
            "tools/call",
            {
                "name": "get_connection_link",
                "arguments": {"project_id": str(uuid.uuid4()), "connector_type": "coingecko"},
            },
        )
    )
    assert is_error
    is_error, _ = _tool_text(
        _rpc(
            client,
            key,
            "tools/call",
            {
                "name": "get_connection_link",
                "arguments": {"project_id": str(project.id), "connector_type": "not_a_connector"},
            },
        )
    )
    assert is_error


def test_a_tenant_wide_connection_lists_and_creates_projects_through_mcp(
    client: TestClient, db_session: Session
) -> None:
    tenant_admin = make_user(db_session, is_admin=True)
    project = make_project(db_session, tenant_admin)
    tokens = connect(client, tenant_admin, None)
    token = tokens["access_token"]
    init = _rpc(client, token, "initialize", {"protocolVersion": "2025-11-25"}).json()
    instructions = init["result"]["instructions"]
    assert "across every project" in instructions
    assert "list_my_projects" in instructions and "create_project" in instructions
    assert "Ask only if the project is still ambiguous" in instructions
    assert "get_lodge_instructions" in instructions and "decision card" in instructions
    assert "source-aware resolution" in instructions
    assert "distinguish waiting from finished" in instructions
    assert "queued job is not a ready app" in instructions
    tools = {t["name"] for t in _rpc(client, token, "tools/list").json()["result"]["tools"]}
    assert {"list_my_projects", "create_project", "publish_app", "merge_branch"} <= tools

    is_error, text = _tool_text(
        _rpc(
            client,
            token,
            "tools/call",
            {"name": "create_project", "arguments": {"body": {"name": "Made by the agent"}}},
        )
    )
    assert not is_error, text
    created = json.loads(text)
    is_error, text = _tool_text(_rpc(client, token, "tools/call", {"name": "list_my_projects"}))
    assert not is_error
    assert {str(project.id), created["id"]} <= {row["id"] for row in json.loads(text)}
