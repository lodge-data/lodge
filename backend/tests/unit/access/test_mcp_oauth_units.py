"""Pure pieces of the MCP server and its OAuth layer: URIs, consent tokens, tool building."""

from __future__ import annotations

import json
import uuid

import pytest

from backend.api.mcp.tools import BODY_ARGUMENT, BRANCH_ARGUMENT, build_tools
from backend.api.oauth.authorization_request import (
    AuthorizationRequest,
    sign_consent,
    verify_consent,
)
from backend.api.oauth.clients import redirect_uri_problem
from backend.api.oauth.config import grantable_scopes
from backend.api.public_contract import public_operations
from backend.core.auth.viewer_principal import PUBLIC_APP_PATH_PREFIX

pytestmark = pytest.mark.unit


@pytest.mark.parametrize(
    "uri",
    [
        "https://claude.ai/api/mcp/auth_callback",
        "https://chatgpt.com/connector_platform_oauth_redirect",
        "http://localhost:33418/callback",
        "http://127.0.0.1:5000/cb",
        "http://[::1]:8080/cb",
        "com.example.agent:/oauth/callback",
    ],
)
def test_allowed_redirect_uris(uri: str) -> None:
    assert redirect_uri_problem(uri) is None


@pytest.mark.parametrize(
    "uri",
    [
        "http://example.com/cb",
        "http://localhost.evil.com/cb",
        "http://127.0.0.1@evil.com/cb",
        "https://claude.ai/cb#x",
        "https://u:p@claude.ai/cb",
        "https://claude.ai/cb with space",
        "javascript:alert(1)",
        "data:text/html,x",
        "file:///etc/passwd",
        "ftp://example.com/x",
        "myapp://cb",
        "com.example.app://host/cb",
        "https://claude.ai:notaport/cb",
        "",
        "x" * 2001,
    ],
)
def test_refused_redirect_uris(uri: str) -> None:
    assert redirect_uri_problem(uri) is not None


def _request() -> AuthorizationRequest:
    return AuthorizationRequest(
        client_id="lmc_x",
        client_name="Agent",
        redirect_uri="http://127.0.0.1:1/cb",
        code_challenge="a" * 43,
        scopes=("read:projects",),
        resource="https://lodge.test/api/mcp",
        state="s",
    )


ORG = uuid.uuid4()


def test_consent_token_round_trip_and_binding(monkeypatch: pytest.MonkeyPatch) -> None:
    from datetime import timedelta

    from backend.api.oauth import authorization_request
    from backend.core.auth.tokens import create_auth_token

    token = sign_consent(_request(), user_id="u1", tenant_id=ORG)
    assert verify_consent(token, user_id="u1", tenant_id=ORG) == _request()
    with pytest.raises(ValueError, match="different Lodge account"):
        verify_consent(token, user_id="u2", tenant_id=ORG)
    for switched in (uuid.uuid4(), None):
        with pytest.raises(ValueError, match="switched organizations"):
            verify_consent(token, user_id="u1", tenant_id=switched)
    with pytest.raises(ValueError, match="not valid"):
        verify_consent(token[:-3] + "abc", user_id="u1", tenant_id=ORG)
    session_jwt = create_auth_token({"sub": "u1", "type": "access"}, timedelta(minutes=5))
    with pytest.raises(ValueError, match="not valid"):
        verify_consent(session_jwt, user_id="u1", tenant_id=ORG)
    monkeypatch.setattr(authorization_request, "CONSENT_TOKEN_LIFETIME", timedelta(seconds=-5))
    expired = sign_consent(_request(), user_id="u1", tenant_id=ORG)
    with pytest.raises(ValueError, match="expired"):
        verify_consent(expired, user_id="u1", tenant_id=ORG)


def test_grantable_scopes_are_the_public_operation_scopes_including_merge() -> None:
    scopes = grantable_scopes()
    assert {"merge:branches", "write:projects", "read:apps", "write:apps"} <= set(scopes)
    assert "read:projects" in scopes
    assert not {"admin:tenants", "manage:keys", "write:users"} & set(scopes)


def _public_spec() -> dict:
    from backend.api.public_openapi import build_public_openapi
    from backend.main import app

    return build_public_openapi(app.openapi())


def test_every_reviewed_operation_becomes_a_well_formed_tool() -> None:
    spec = _public_spec()
    tools = build_tools(spec)
    expected = {
        op["path"] + " " + op["method"].upper()
        for op in public_operations()
        if not op["path"].startswith(PUBLIC_APP_PATH_PREFIX)
        # The built-in get_lodge_instructions tool already serves these.
        and op["path"] != "/api/agent-instructions"
    }
    assert {f"{tool.path} {tool.method}" for tool in tools.values()} == expected
    for tool in tools.values():
        schema = tool.definition["inputSchema"]
        encoded = json.dumps(schema)
        assert "#/components/" not in encoded
        for ref in {part.split('"')[0] for part in encoded.split('"$ref": "#/$defs/')[1:]}:
            assert ref in schema["$defs"], (tool.name, ref)
        assert set(schema["required"]) <= set(schema["properties"])
        assert (BRANCH_ARGUMENT in schema["properties"]) == tool.project_scoped
        assert (BODY_ARGUMENT in schema["properties"]) == (tool.body_content_type is not None)


def test_upload_tool_takes_files_as_base64_objects() -> None:
    tool = build_tools(_public_spec())["upload_file_asset"]
    file_schema = tool.definition["inputSchema"]["properties"]["body"]["properties"]["file"]
    assert file_schema["required"] == ["filename", "content_base64"]
    assert tool.file_fields == frozenset({"file"})
