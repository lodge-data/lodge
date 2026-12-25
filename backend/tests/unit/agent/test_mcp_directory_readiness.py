"""What AI-agent directories (Claude, ChatGPT, the MCP registry, Glama, Cursor) check.

Truthful tool annotations, tool-level auth declarations, loopback redirects on
any port, the domain proofs each directory fetches, and the signup link the
sign-in page offers a person an AI app sent to connect.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.mcp import app_preview, connection_link, prompts, work_progress
from backend.api.mcp.annotations import EFFECTS, annotations_for, as_listed, effect_of
from backend.api.mcp.directory_proofs import GLAMA_SCHEMA
from backend.api.mcp.directory_proofs import router as proofs_router
from backend.api.mcp.tools import build_tools
from backend.api.oauth.clients import redirect_uri_registered
from backend.api.public_contract import public_operations
from backend.api.self_serve_agent_signup import agent_signup_url
from backend.config import settings
from backend.config.directory_listings import DirectoryListingSettings
from backend.core.auth.viewer_principal import PUBLIC_APP_PATH_PREFIX

pytestmark = pytest.mark.unit

_HINTS = ("readOnlyHint", "destructiveHint", "idempotentHint", "openWorldHint")


@pytest.fixture(scope="module")
def tools() -> dict:
    from backend.api.public_openapi import build_public_openapi
    from backend.main import app

    return build_tools(build_public_openapi(app.openapi()))


def test_every_write_operation_declares_its_effect() -> None:
    for op in public_operations():
        if op["path"].startswith(PUBLIC_APP_PATH_PREFIX):
            continue
        method = op["method"].upper()
        effect = effect_of(method, op["path"])
        assert effect in EFFECTS
        if method in ("POST", "PUT", "PATCH"):
            assert op.get("mcp_effect") in EFFECTS, (method, op["path"])
        else:
            assert "mcp_effect" not in op, (method, op["path"])


def test_an_undeclared_write_is_refused_rather_than_guessed(monkeypatch) -> None:
    from backend.api.mcp import annotations

    monkeypatch.setattr(
        annotations,
        "_declarations",
        lambda: {("POST", "/api/x"): {"method": "post", "path": "/api/x"}},
    )
    with pytest.raises(RuntimeError, match="must declare mcp_effect"):
        effect_of("POST", "/api/x")


@pytest.mark.parametrize(
    ("name", "read_only", "destructive", "open_world"),
    [
        ("list_my_projects", True, False, False),
        ("traverse_relationships", True, False, False),
        ("get_entities_batch", True, False, False),
        ("create_entity", False, False, False),
        ("upload_file_asset", False, False, False),
        ("upload_table", False, True, False),
        ("issue_machine_telemetry_token", False, True, False),
        ("assert_entity_property_from_document", False, True, False),
        ("merge_branch", False, True, False),
        ("accept_resolution_decision", False, True, False),
        ("restore_table_version", False, True, False),
        ("update_entity_profile", False, True, False),
        ("cancel_pipeline_run", False, True, False),
        ("delete_entity", False, True, False),
        ("publish_app", False, True, True),
        ("create_connector", False, False, True),
        ("read_live_source_row", True, False, True),
    ],
)
def test_annotations_say_what_the_tool_does(
    tools: dict, name: str, read_only: bool, destructive: bool, open_world: bool
) -> None:
    hints = tools[name].definition["annotations"]
    assert hints["readOnlyHint"] is read_only
    assert hints["destructiveHint"] is destructive
    assert hints["openWorldHint"] is open_world


def test_every_tool_meets_the_directory_definition_rules(tools: dict) -> None:
    definitions = [
        *(tool.definition for tool in tools.values()),
        *(
            as_listed(definition)
            for definition in (
                prompts.INSTRUCTIONS_TOOL_DEFINITION,
                work_progress.TOOL_DEFINITION,
                app_preview.TOOL_DEFINITION,
                connection_link.TOOL_DEFINITION,
            )
        ),
    ]
    for definition in definitions:
        name = definition["name"]
        assert 0 < len(name) <= 64, name
        assert definition["title"], name
        assert definition["annotations"]["title"] == definition["title"], name
        for argument, schema in definition["inputSchema"]["properties"].items():
            assert "type" in schema, (name, argument)
        assert all(isinstance(definition["annotations"][hint], bool) for hint in _HINTS), name
        assert not (
            definition["annotations"]["readOnlyHint"]
            and definition["annotations"]["destructiveHint"]
        ), name
        for schemes in (definition["securitySchemes"], definition["_meta"]["securitySchemes"]):
            assert schemes and all(scheme["type"] == "oauth2" for scheme in schemes), name


def _pointers(node: object) -> list[str]:
    found: list[str] = []
    if isinstance(node, dict):
        if isinstance(node.get("$ref"), str):
            found.append(node["$ref"])
        discriminator = node.get("discriminator")
        if isinstance(discriminator, dict) and "propertyName" in discriminator:
            found.extend(discriminator.get("mapping", {}).values())
        for value in node.values():
            found.extend(_pointers(value))
    elif isinstance(node, list):
        for value in node:
            found.extend(_pointers(value))
    return found


def test_every_schema_reference_resolves_inside_its_tool(tools: dict) -> None:
    """Clients validate a tool's input schema alone; a pointer outside it breaks the tool."""

    for tool in tools.values():
        schema = tool.definition["inputSchema"]
        for pointer in _pointers(schema):
            assert pointer.startswith("#/$defs/"), (tool.name, pointer)
            assert pointer.removeprefix("#/$defs/") in schema["$defs"], (tool.name, pointer)


def test_a_referenced_argument_states_the_type_it_points_at(tools: dict) -> None:
    """Claude's connector review flags an argument whose schema is only a ``$ref``."""

    body = tools["rename_folder"].definition["inputSchema"]["properties"]["body"]
    assert body["$ref"] == "#/$defs/FolderRename" and body["type"] == "object"
    sort = tools["get_project_workspace"].definition["inputSchema"]["properties"]["sort"]
    assert sort["type"] == "string" and sort["default"] == "updated_at"


def test_json_types_follow_refs_and_unions_and_never_guess() -> None:
    from backend.api.mcp.tools import _json_types

    schemas = {
        "Kind": {"enum": ["a", "b"], "type": "string"},
        "Either": {"oneOf": [{"$ref": "#/components/schemas/Kind"}, {"type": "integer"}]},
        "Loop": {"$ref": "#/components/schemas/Loop"},
    }
    assert _json_types({"$ref": "#/components/schemas/Either"}, schemas) == ["string", "integer"]
    assert _json_types({"anyOf": [{"type": "string"}, {"type": "null"}]}, schemas) == [
        "string",
        "null",
    ]
    assert _json_types({"anyOf": [{"type": "string"}, {"not": {}}]}, schemas) == []
    assert _json_types({"$ref": "#/components/schemas/Loop"}, schemas) == []


def test_tool_security_schemes_name_the_tool_scopes(tools: dict) -> None:
    tool = tools["create_entity"]
    expected = [{"type": "oauth2", "scopes": list(tool.scopes)}]
    assert tool.definition["securitySchemes"] == expected
    assert tool.definition["_meta"]["securitySchemes"] == expected
    progress = as_listed(work_progress.TOOL_DEFINITION)
    assert progress["_meta"]["ui"] == work_progress.TOOL_DEFINITION["_meta"]["ui"]
    assert annotations_for("GET", tools["list_my_projects"].path)["idempotentHint"] is True


@pytest.mark.parametrize(
    ("requested", "registered", "expected"),
    [
        ("http://localhost:51234/callback", ["http://localhost:33418/callback"], True),
        ("http://127.0.0.1:51234/callback", ["http://localhost:33418/callback"], True),
        ("http://[::1]:9/callback", ["http://127.0.0.1/callback"], True),
        ("http://localhost:51234/other", ["http://localhost:33418/callback"], False),
        ("http://localhost:51234/callback?x=1", ["http://localhost:33418/callback"], False),
        (
            "https://claude.ai/api/mcp/auth_callback",
            ["https://claude.ai/api/mcp/auth_callback"],
            True,
        ),
        (
            "https://claude.ai:8443/api/mcp/auth_callback",
            ["https://claude.ai/api/mcp/auth_callback"],
            False,
        ),
        ("http://evil.com:1/callback", ["http://localhost:33418/callback"], False),
        ("http://localhost:1/callback#frag", ["http://localhost:33418/callback"], False),
        ("http://localhost:1/callback", ["https://localhost/callback"], False),
        (None, ["http://localhost:33418/callback"], False),
    ],
)
def test_loopback_redirects_match_on_any_port_and_nothing_else_is_loose(
    requested: str | None, registered: list[str], expected: bool
) -> None:
    assert redirect_uri_registered(requested, registered) is expected


@pytest.fixture
def proofs_client() -> TestClient:
    app = FastAPI()
    app.include_router(proofs_router)
    return TestClient(app)


def test_unset_directory_proofs_answer_404(proofs_client: TestClient, monkeypatch) -> None:
    for field in ("mcp_registry_auth_proof", "openai_apps_challenge", "glama_claim"):
        monkeypatch.setattr(settings, field, "")
    for path in ("mcp-registry-auth", "openai-apps-challenge", "glama.json"):
        assert proofs_client.get(f"/.well-known/{path}").status_code == 404


def test_set_directory_proofs_are_served_verbatim(proofs_client: TestClient, monkeypatch) -> None:
    monkeypatch.setattr(settings, "mcp_registry_auth_proof", "v=MCPv1; k=ed25519; p=abc=")
    monkeypatch.setattr(settings, "openai_apps_challenge", "tok-123")
    monkeypatch.setattr(settings, "glama_claim", "glama_claim_xyz")

    registry = proofs_client.get("/.well-known/mcp-registry-auth")
    assert registry.status_code == 200
    assert registry.text == "v=MCPv1; k=ed25519; p=abc="
    assert registry.headers["content-type"].startswith("text/plain")
    assert proofs_client.get("/.well-known/openai-apps-challenge").text == "tok-123"
    assert proofs_client.get("/.well-known/glama.json").json() == {
        "$schema": GLAMA_SCHEMA,
        "claim": "glama_claim_xyz",
    }


@pytest.mark.parametrize("value", ["two\nlines", "x" * 4097])
def test_a_directory_proof_must_be_one_short_line(value: str) -> None:
    with pytest.raises(ValueError):
        DirectoryListingSettings(glama_claim=value)


def test_agent_signup_link_is_absent_without_self_serve(monkeypatch) -> None:
    monkeypatch.setattr(settings, "self_serve_enabled", False)
    assert agent_signup_url() is None


def test_agent_signup_link_preselects_a_configured_use_case(monkeypatch) -> None:
    import uuid

    monkeypatch.setattr(settings, "self_serve_enabled", True)
    monkeypatch.setattr(
        settings, "self_serve_signup_public_url", "https://joinlodge.com/signup.html"
    )
    monkeypatch.setattr(settings, "self_serve_use_case_templates", {"mill-power": uuid.uuid4()})

    monkeypatch.setattr(settings, "self_serve_agent_signup_use_case", "mill-power")
    assert agent_signup_url() == (
        "https://joinlodge.com/signup.html?utm_source=ai-agent&use_case=mill-power"
    )
    monkeypatch.setattr(settings, "self_serve_agent_signup_use_case", "not-offered")
    assert agent_signup_url() == "https://joinlodge.com/signup.html?utm_source=ai-agent"
