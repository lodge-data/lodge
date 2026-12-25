"""Chat clients can read current product guidance through the real MCP transport."""

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.tests.api.access.oauth_mcp_support import (  # noqa: F401
    issue_key,
    make_user,
    no_admission_maintenance,
)
from backend.tests.api.agent.test_mcp_endpoint import _rpc, _tool_text

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("no_admission_maintenance")]


@pytest.mark.parametrize(
    "topic, expected",
    [
        ("library", "Owner only"),
        ("access", "Custom"),
        ("apps", "writer authority"),
    ],
)
def test_read_only_connection_can_learn_about_capabilities_it_cannot_administer(
    client: TestClient, db_session: Session, topic: str, expected: str
) -> None:
    person = make_user(db_session)
    key = issue_key(db_session, person, ["read:projects"])
    response = _rpc(
        client,
        key,
        "tools/call",
        {
            "name": "get_lodge_instructions",
            "arguments": {"topic": topic},
        },
    )
    error, text = _tool_text(response)
    assert not error
    assert expected.lower() in text.lower()
    assert "Source: docs/" in text
    if topic == "apps":
        assert "#### apps.use-lodge-styling" in text
        assert "A button or input with a className is styled only by its classes" in text
        assert "Check the rendered app in both light and dark mode" in text
    else:
        assert "Product controls outside this MCP connection" in text


@pytest.mark.parametrize(
    "topic, expected",
    [("platform", "apps.chat-is-built-in"), ("ui", "/projects/:projectId/members")],
)
def test_read_only_connection_can_learn_the_interface_and_built_in_features(
    client: TestClient, db_session: Session, topic: str, expected: str
) -> None:
    person = make_user(db_session)
    key = issue_key(db_session, person, ["read:projects"])
    response = _rpc(
        client, key, "tools/call", {"name": "get_lodge_instructions", "arguments": {"topic": topic}}
    )
    error, text = _tool_text(response)
    assert not error
    assert expected in text
    assert "Source: backend/core/agent/platform_guide" in text


@pytest.mark.parametrize(
    "arguments", [[], {"extra": "ignored"}, {"topic": 1}, {"topic": "../../secret"}]
)
def test_instruction_topic_arguments_do_not_read_arbitrary_files(
    client: TestClient, db_session: Session, arguments
) -> None:
    person = make_user(db_session)
    key = issue_key(db_session, person, ["read:projects"])
    response = _rpc(
        client, key, "tools/call", {"name": "get_lodge_instructions", "arguments": arguments}
    )
    assert response.json()["error"]["code"] == -32602


def test_existing_instruction_call_includes_upload_reference_and_project_credential_context(
    client: TestClient, db_session: Session
) -> None:
    from backend.tests.api.access.oauth_mcp_support import make_project

    person = make_user(db_session, tenant_id=None, is_admin=True)
    project = make_project(db_session, person)
    key = issue_key(db_session, person, ["read:projects"], [project.id])
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {key}"}).json()
    assert me["is_admin"] is False
    result = _rpc(client, key, "tools/call", {"name": "get_lodge_instructions"}).json()["result"]
    assert not result["isError"]
    text = "\n".join(item["text"] for item in result["content"])
    assert '"name": "uploadFile"' in text
    assert '"name": "uploadDocument"' in text
    assert person.email in text
    assert "Project-restricted credential: yes" in text
    assert "This flag does not establish whether the human account is an" in text
    assert "key_owner_is_admin" not in me


def test_empty_project_allowlist_is_not_described_as_org_wide(
    client: TestClient, db_session: Session
) -> None:
    person = make_user(db_session)
    key = issue_key(db_session, person, ["read:projects"], [])
    result = _rpc(client, key, "initialize", {"protocolVersion": "2025-11-25"}).json()["result"]
    assert "no approved projects" in result["instructions"]
    assert "across every project" not in result["instructions"]
