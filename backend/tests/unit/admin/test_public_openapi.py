"""The generated customer contract exposes only reviewed API-key operations."""

from __future__ import annotations

import json
from pathlib import Path

from backend.api.public_contract import match_public_operation
from backend.api.public_openapi import build_public_openapi
from backend.main import app

REPO_ROOT = Path(__file__).resolve().parents[4]


def _operations(spec: dict) -> list[dict]:
    return [
        operation
        for path_item in spec["paths"].values()
        for method, operation in path_item.items()
        if method != "parameters"
    ]


def test_public_contract_matches_committed_generated_spec() -> None:
    actual = build_public_openapi(app.openapi())
    committed = json.loads((REPO_ROOT / "docs" / "public-openapi.json").read_text())
    assert actual == committed


def _nullable_any_schemas(node: object, where: str = "") -> list[str]:
    found: list[str] = []
    if isinstance(node, dict):
        variants = node.get("anyOf")
        if isinstance(variants, list) and {} in variants:
            found.append(where)
        for key, value in node.items():
            found.extend(_nullable_any_schemas(value, f"{where}/{key}"))
    elif isinstance(node, list):
        for index, value in enumerate(node):
            found.extend(_nullable_any_schemas(value, f"{where}/{index}"))
    return found


def test_public_contract_has_no_empty_schema_inside_any_of() -> None:
    # typescript-fetch emits converters that do not compile for an empty
    # schema inside anyOf, so any JSON value must be written as a bare {}.
    spec = build_public_openapi(app.openapi())

    offenders = _nullable_any_schemas(spec)

    assert offenders == []


def test_public_operation_names_are_short_and_unique() -> None:
    paths = build_public_openapi(app.openapi())["paths"]
    operation_ids = [
        operation["operationId"]
        for item in paths.values()
        for operation in item.values()
        if isinstance(operation, dict) and "operationId" in operation
    ]
    assert len(operation_ids) == len(set(operation_ids))
    assert all("_api_" not in name for name in operation_ids)
    assert paths["/api/admin/pipelines/branches"]["post"]["operationId"] == "create_branch"
    assert paths["/api/admin/entity-types"]["get"]["operationId"] == "list_entity_types"
    assert paths["/api/admin/relationship-types"]["get"]["operationId"] == "list_relationship_types"


def test_public_contract_names_its_credential_and_scopes() -> None:
    spec = build_public_openapi(app.openapi())
    schemes = spec["components"]["securitySchemes"]
    assert set(schemes) == {"ApiKeyBearer", "PublicAppEndUserBearer"}
    assert schemes["PublicAppEndUserBearer"]["scheme"] == "bearer"
    assert schemes["PublicAppEndUserBearer"]["bearerFormat"] == "JWT"
    for path, item in spec["paths"].items():
        for method, operation in item.items():
            if method == "parameters":
                continue
            # A public app's routes take its app id or link in the path; an app
            # whose users sign in also takes their end-user token, never an API key.
            public_app = path.startswith("/api/public-apps/")
            if public_app:
                assert operation["security"] == [{}, {"PublicAppEndUserBearer": []}]
                assert "401" in operation["responses"]
            else:
                assert operation["security"] == [{"ApiKeyBearer": []}]
            assert isinstance(operation["x-lodge-required-scopes"], list)
            assert isinstance(operation["x-lodge-project-scoped"], bool)


def test_public_contract_excludes_privileged_and_browser_routes() -> None:
    paths = build_public_openapi(app.openapi())["paths"]
    assert "/api/admin/tenants" not in paths
    assert "/api/admin/users" not in paths
    assert "/api/auth/login" not in paths
    assert "/api/auth/me/sessions" not in paths
    assert "/api/app-workspaces/fetch" not in paths
    assert "/api/ontology/operation-runs/{run_id}/approve" not in paths
    assert "/api/ontology/operation-runs/bulk-review" not in paths
    assert "/api/ontology/operation-runs/{run_id}/request-revision" not in paths


def test_public_contract_contains_customer_agent_workflow() -> None:
    paths = build_public_openapi(app.openapi())["paths"]
    assert paths["/api/admin/pipelines/branches"]["post"]["x-lodge-required-scopes"] == [
        "write:branches"
    ]
    assert "get" in paths["/api/admin/pipelines/branches/{branch_id}/changes"]
    assert "patch" in paths["/api/admin/pipelines/branches/{branch_id}/changes/{change_id}"]
    assert "post" in paths["/api/admin/pipelines/branches/{branch_id}/commits"]
    assert "/api/admin/pipelines/branches/{branch_id}/merge-runs" not in paths
    assert "post" in paths["/api/projects/{project_id}/files/upload"]
    assert "post" in paths["/api/ontology/entities"]
    assert "patch" in paths["/api/ontology/operation-types/{operation_type_id}"]
    assert "post" in paths["/api/ontology/operation-runs"]
    assert "post" in paths["/api/ontology/operation-runs/{run_id}/execute"]
    assert "post" in paths["/api/ontology/operation-runs/{run_id}/cancel"]
    assert "get" in paths["/api/ontology/operation-runs/{run_id}/events"]
    assert "get" in paths["/api/ontology/operational-runtime"]
    assert "patch" in paths["/api/app-workspaces/{workspace_id}"]
    assert "post" in paths["/api/admin/entity-resolution-runs"]
    assert "post" in paths["/api/admin/entity-resolution-decisions/{decision_id}/accept"]


def test_public_contract_covers_connector_lifecycle_after_authorization() -> None:
    paths = build_public_openapi(app.openapi())["paths"]
    assert "get" in paths["/api/connectors/types"]
    assert {"get", "post"} <= set(paths["/api/connectors"])
    assert {"get", "patch"} <= set(paths["/api/connectors/{connector_id}"])
    # A connection never syncs on its own; pipelines run it.
    assert "/api/connectors/{connector_id}/sync" not in paths
    assert "/api/admin/pipelines/connectors/{connector_id}/base" not in paths
    assert "get" in paths["/api/connectors/{connector_id}/sync-runs"]
    assert "post" in paths["/api/connectors/{connector_id}/credentials"]
    for path in ("/api/documents", "/api/documents/{document_id}/chunks"):
        assert "get" in paths[path]
    original = paths["/api/documents/{document_id}/original"]["get"]
    assert original["responses"]["200"]["content"] == {
        "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
    }
    assert {"get", "post"} <= set(paths["/api/ontology/operational-rules"])
    assert "post" in paths["/api/ontology/operational-rules/{rule_id}/enabled"]


def test_public_contract_excludes_browser_and_destructive_connector_routes() -> None:
    paths = build_public_openapi(app.openapi())["paths"]
    # The OAuth handshake needs a browser. Removing a connector the caller owns is
    # public (branch-safe, connection-owner gated); purging its data stays with a person.
    assert not any("/oauth/" in path for path in paths)
    assert "delete" in paths["/api/connectors/{connector_id}"]
    assert "/api/connectors/{connector_id}/purge-data" not in paths
    # The tenant-wide connector hub is an administrator surface.
    assert not any(path.startswith("/api/admin/connectors") for path in paths)


def test_public_contract_covers_project_automation() -> None:
    paths = build_public_openapi(app.openapi())["paths"]
    assert {"get", "post"} <= set(paths["/api/ontology/functions"])
    assert "post" in paths["/api/ontology/functions/{function_id}/dry-run"]
    assert {"get", "post"} <= set(paths["/api/admin/pipelines/definitions"])
    assert "post" in paths["/api/admin/pipelines/definitions/{definition_id}/runs"]
    assert "post" in paths["/api/admin/pipelines/runs/{run_id}/cancel"]
    assert {"get", "patch"} <= set(paths["/api/admin/pipelines/agent-tasks/{agent_task_id}"])
    assert "post" in paths["/api/projects/{project_id}/ontology/tabular/mappings"]
    assert "post" in paths["/api/ontology/tabular/mappings/{mapping_id}/materialize"]


def test_public_contract_excludes_automation_review_and_teardown() -> None:
    paths = build_public_openapi(app.openapi())["paths"]
    # Package access is a reviewer's decision; archiving and purges stay with a person.
    assert not any("function-package-requests" in path for path in paths)
    assert "delete" not in paths["/api/admin/pipelines/definitions/{definition_id}"]
    assert not any("purge" in path or "repair" in path for path in paths)
    assert not any("/proposals" in path and "tabular" in path for path in paths)


def test_public_operation_surface_excludes_human_review_controls() -> None:
    paths = build_public_openapi(app.openapi())["paths"]
    operation_paths = {path for path in paths if "/operation-" in path}

    assert operation_paths == {
        "/api/ontology/operation-types",
        "/api/ontology/operation-types/{operation_type_id}",
        "/api/ontology/operation-runs",
        "/api/ontology/operation-runs/{run_id}/cancel",
        "/api/ontology/operation-runs/{run_id}/execute",
        "/api/ontology/operation-runs/{run_id}/events",
    }


def test_public_operation_policy_is_typed_for_generated_clients() -> None:
    schemas = build_public_openapi(app.openapi())["components"]["schemas"]
    policy = schemas["OperationApprovalPolicy"]

    assert "allow_auto_execute" in policy["properties"]
    assert "auto_execute" not in policy["properties"]
    assert policy["properties"]["required_role"]["anyOf"][0]["enum"] == [
        "viewer",
        "editor",
        "admin",
    ]


def test_public_contract_marks_file_uploads_as_binary_for_sdk_generators() -> None:
    spec = build_public_openapi(app.openapi())
    upload = spec["paths"]["/api/projects/{project_id}/files/upload"]["post"]
    body_ref = upload["requestBody"]["content"]["multipart/form-data"]["schema"]["$ref"]
    schema_name = body_ref.rsplit("/", 1)[-1]
    file_schema = spec["components"]["schemas"][schema_name]["properties"]["file"]

    assert file_schema["contentMediaType"] == "application/octet-stream"
    assert file_schema["format"] == "binary"


def test_public_contract_types_media_fields_and_file_downloads() -> None:
    spec = build_public_openapi(app.openapi())
    paths = spec["paths"]
    upload = paths["/api/projects/{project_id}/files/upload"]["post"]
    body_ref = upload["requestBody"]["content"]["multipart/form-data"]["schema"]["$ref"]
    properties = spec["components"]["schemas"][body_ref.rsplit("/", 1)[-1]]["properties"]

    assert properties["media_source_class"]["anyOf"][0]["enum"] == [
        "observed",
        "imported",
        "inferred",
        "simulated",
    ]
    assert properties["media_role"]["anyOf"][0]["enum"] == [
        "single",
        "before",
        "after",
        "preview",
    ]

    download = paths["/api/projects/{project_id}/files/{file_id}/content"]["get"]
    for status_code in ("200", "206"):
        content = download["responses"][status_code]["content"]
        assert content == {
            "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
        }


def test_generated_typescript_fetch_runtime_preserves_binary_responses() -> None:
    data_api = (REPO_ROOT / "sdks/generated/typescript/src/apis/DataApi.ts").read_text()
    runtime = (REPO_ROOT / "sdks/generated/typescript/src/runtime.ts").read_text()

    assert "Promise<runtime.ApiResponse<Blob>>" in data_api
    assert "new runtime.BlobApiResponse(response)" in data_api
    assert "return await this.raw.blob();" in runtime


def test_public_names_read_as_sdk_methods_not_urls() -> None:
    spec = build_public_openapi(app.openapi())
    paths = spec["paths"]
    assert paths["/api/ontology/entities"]["post"]["operationId"] == "create_entity"
    assert paths["/api/ontology/operation-runs"]["post"]["operationId"] == "create_operation_run"
    assert paths["/api/ontology/operation-types"]["get"]["operationId"] == "list_operation_types"
    assert paths["/api/admin/pipelines/runs/{run_id}"]["get"]["operationId"] == "get_pipeline_run"
    assert paths["/api/app-workspaces/{workspace_id}"]["patch"]["operationId"] == (
        "update_app_workspace"
    )
    assert not [name for name in spec["components"]["schemas"] if name.startswith("Body_")]
    titles = [
        content["schema"].get("title", "")
        for item in paths.values()
        for operation in item.values()
        if isinstance(operation, dict)
        for response in operation.get("responses", {}).values()
        for content in response.get("content", {}).values()
    ]
    assert not [title for title in titles if title.startswith("Response ")]


def test_public_contract_covers_bulk_data_engineering() -> None:
    paths = build_public_openapi(app.openapi())["paths"]
    assert paths["/api/tables/upload"]["post"]["x-lodge-required-scopes"] == ["write:documents"]
    assert "get" in paths["/api/tables"]
    assert "get" in paths["/api/tables/{table_id}"]
    assert "get" in paths["/api/tables/{table_id}/preview"]
    assert "get" in paths["/api/jobs/{job_id}"]
    assert paths["/api/ontology/entities/page"]["get"]["operationId"] == "query_entities"
    assert "post" in paths["/api/ontology/entities/batch"]
    assert "get" in paths["/api/ontology/entities/{entity_id}/timeseries/{property_name}"]
    # Destructive table operations stay with a person.
    assert "delete" not in paths["/api/tables/{table_id}"]


def test_manifest_entries_bind_exactly_the_resolved_route_parameters() -> None:
    entity = "/api/ontology/entities/{entity_id}"
    assert (
        match_public_operation("GET", "/api/ontology/entities/abc", {"entity_id": "abc"})["path"]
        == entity
    )
    assert match_public_operation("GET", "/api/connectors/accounts", {}) is None
    assert match_public_operation("GET", "/api/connectors/accounts", {"x": "accounts"}) is None


_UNTYPED_JSON_RESPONSES: set[str] = set()


def test_public_json_responses_name_their_schema() -> None:
    """Generated clients get a typed model, not ``dict[str, Any]``, for every 2xx body."""

    untyped = set()
    for operation in _operations(build_public_openapi(app.openapi())):
        for code, response in operation["responses"].items():
            schema = response.get("content", {}).get("application/json", {}).get("schema")
            if code.startswith("2") and schema is not None:
                if "$ref" not in json.dumps(schema):
                    untyped.add(operation["operationId"])
    assert untyped <= _UNTYPED_JSON_RESPONSES


def test_app_workspace_update_teaches_changed_files_edits() -> None:
    """MCP tool schemas and SDKs are generated from these descriptions. Without
    them an external agent never learned the patch formats or that files_upsert
    takes only the files that change, and re-uploaded the whole app."""

    spec = build_public_openapi(app.openapi())
    operation = spec["paths"]["/api/app-workspaces/{workspace_id}"]["patch"]
    assert "only the changes" in operation["summary"]
    assert "unified diff" in operation["description"]
    fields = spec["components"]["schemas"]["AppWorkspaceUpdate"]["properties"]
    for name in (
        "expected_revision",
        "name",
        "description",
        "patch",
        "files_upsert",
        "directories_upsert",
        "delete_paths",
        "source_files",
        "replace_source_files",
        "source_directories",
        "dependencies",
    ):
        assert fields[name].get("description"), f"{name} has no description"
    patch = fields["patch"]["description"]
    assert patch.index("unified diff") < patch.index("apply_patch envelope")
    assert "--- a/src/App.tsx\n+++ b/src/App.tsx\n@@ -1,2 +1,2 @@" in patch
    assert "*** Begin Patch\n*** Update File: src/App.tsx" in patch
    assert "Never resend unchanged files" in fields["files_upsert"]["description"]
    assert "409" in fields["expected_revision"]["description"]


def test_library_folder_tools_and_creation_destinations_share_the_public_contract() -> None:
    from backend.api.mcp.tools import build_tools

    spec = build_public_openapi(app.openapi())
    tools = build_tools(spec)
    assert tools["create_folder"].scopes == ("write:library",)
    assert tools["list_folder_children"].scopes == ("read:library",)
    for name in (
        "create_app_workspace",
        "create_pipeline_definition",
        "upload_file_asset",
        "create_transform",
    ):
        folder = tools[name].definition["inputSchema"]["properties"]["x_lodge_library_folder"]
        assert folder["format"] == "uuid"
        assert "shared folder" in folder["description"]
    assert (
        "x_lodge_library_folder"
        not in tools["query_entities"].definition["inputSchema"]["properties"]
    )
    assert "/api/projects/{project_id}/library/folders/{folder_id}/access" not in spec["paths"]


def test_operation_run_creation_takes_an_idempotency_key_on_every_surface() -> None:
    """The retry-safe key reaches HTTP callers as a header and MCP callers as an argument."""

    from backend.api.mcp.tools import build_tools

    spec = build_public_openapi(app.openapi())
    create = spec["paths"]["/api/ontology/operation-runs"]["post"]
    header = next(p for p in create["parameters"] if p["name"] == "Idempotency-Key")
    assert header["in"] == "header" and header.get("required") is not True

    tool = build_tools(spec)["create_operation_run"]
    argument = tool.definition["inputSchema"]["properties"]["idempotency_key"]
    assert "safe to retry" in argument["description"]
    assert [p.wire_name for p in tool.parameters if p.argument == "idempotency_key"] == [
        "Idempotency-Key"
    ]
