"""Deny-by-default OpenAPI contract for customer automation."""

from __future__ import annotations

import copy
import re
from typing import Any

from fastapi import FastAPI
from fastapi.openapi.docs import get_swagger_ui_html
from fastapi.responses import HTMLResponse, JSONResponse

from backend.api.public_contract import public_operations
from backend.core.auth.viewer_principal import PUBLIC_APP_PATH_PREFIX

_HTTP_METHODS = frozenset({"delete", "get", "head", "options", "patch", "post", "put"})
_GENERIC_OPERATION_NAMES = {
    ("/api/admin/entity-types", "list_"): "list_entity_types",
    ("/api/admin/entity-types", "create"): "create_entity_type",
    ("/api/admin/entity-types/{type_id}", "get_one"): "get_entity_type",
    ("/api/admin/entity-types/{type_id}", "update"): "update_entity_type",
    ("/api/admin/relationship-types", "list_"): "list_relationship_types",
    ("/api/admin/relationship-types", "create"): "create_relationship_type",
    ("/api/admin/relationship-types/{type_id}", "get_one"): "get_relationship_type",
    ("/api/admin/relationship-types/{type_id}", "update"): "update_relationship_type",
    ("/api/admin/entity-types/{type_id}", "delete"): "delete_entity_type",
    ("/api/admin/entity-types/{type_id}/deprecate", "deprecate"): "deprecate_entity_type",
    ("/api/admin/entity-types/{type_id}/undeprecate", "undeprecate"): "undeprecate_entity_type",
    ("/api/admin/relationship-types/{type_id}", "delete"): "delete_relationship_type",
    (
        "/api/admin/relationship-types/{type_id}/deprecate",
        "deprecate",
    ): "deprecate_relationship_type",
    (
        "/api/admin/relationship-types/{type_id}/undeprecate",
        "undeprecate",
    ): "undeprecate_relationship_type",
    ("/api/app-workspaces/{workspace_id}", "archive_workspace"): "delete_app_workspace",
    ("/api/admin/entity-types/{type_id}/place-geometry", "place_geometry"): (
        "place_entity_type_geometry"
    ),
}


# Route handler names that read badly as SDK methods: HTTP verbs instead of
# list/create/update, internal suffixes, or names ambiguous across the client
# (operation runs, pipeline runs, and resolution runs all live in one package).
_OPERATION_NAMES = {
    "my_projects": "list_my_projects",
    "get_effective": "get_effective_ontology",
    "verify_quote": "verify_document_quote",
    "review_branch": "list_branch_changes",
    "branch_commit_history": "list_branch_commits",
    "commit_project_branch": "commit_branch",
    "merge_project_branch": "merge_branch",
    "recover_project_branch_leftovers": "recover_branch_leftovers",
    "rebase_project_branch_resolution": "rebase_branch_resolution",
    "create_entity_manual": "create_entity",
    "create_relationship_manual": "create_relationship",
    "page_entities": "query_entities",
    "batch_entities": "get_entities_batch",
    "batch_entity_relationships": "get_entity_relationships_batch",
    "batch_entity_timeseries_snapshot": "get_entity_timeseries_snapshots_batch",
    "get_entity_property_values": "list_property_values",
    "read_dependencies": "get_ontology_dependencies",
    "get_operation_types": "list_operation_types",
    "post_operation_type": "create_operation_type",
    "patch_operation_type": "update_operation_type",
    "get_operation_runs": "list_operation_runs",
    "post_operation_run": "create_operation_run",
    "cancel_run": "cancel_operation_run",
    "execute_run": "execute_operation_run",
    "list_project_functions": "list_functions",
    "list_definitions": "list_pipeline_definitions",
    "create_definition": "create_pipeline_definition",
    "get_definition": "get_pipeline_definition",
    "patch_definition": "update_pipeline_definition",
    "list_definition_versions": "list_pipeline_definition_versions",
    "pause_definition": "pause_pipeline_definition",
    "resume_definition": "resume_pipeline_definition",
    "start_run": "start_pipeline_run",
    "start_trigger_run": "start_pipeline_trigger_run",
    "list_runs": "list_pipeline_runs",
    "get_run": "get_pipeline_run",
    "list_project_agent_tasks": "list_agent_tasks",
    "get_job": "get_ingestion_job",
    "list_workspaces": "list_app_workspaces",
    "create_workspace": "create_app_workspace",
    "get_workspace": "get_app_workspace",
    "patch_workspace": "update_app_workspace",
    "get_publication": "get_app_publication",
    "publish_publication": "publish_app",
    "revoke_public_app": "unpublish_app",
    "get_public_app_access": "get_app_publication_access",
    "patch_entity_resolution_contract": "update_entity_resolution_contract",
    "disconnect_connector": "delete_connector",
    "retire_mapping": "retire_tabular_mapping",
    "pause_mapping": "pause_tabular_mapping",
    "resume_mapping": "resume_tabular_mapping",
    "update_public_app_access": "update_app_publication_access",
    "test_public_app_access": "test_app_publication_access",
    "check_step_access": "check_connector_access",
    "change_run_connection": "update_operation_run_connection",
    "patch_run_parameters": "update_operation_run_parameters",
    "patch_run_target_properties": "update_operation_run_target_properties",
    "archive_collection": "delete_collection",
    "upsert_field_value": "set_custom_field_value",
    "upsert_note": "set_note",
    "delete_tag_by_label": "delete_tag",
    "instantiate_from_template": "create_transform_from_template",
    "enqueue_table_transaction_restore": "restore_table_transaction",
    "cancel_table_restore": "cancel_table_restore_run",
    "get_workspace_file": "get_app_workspace_file",
}


def _customer_operation_id(path: str, method: str, source_id: str) -> str:
    """Keep endpoint names stable without FastAPI's URL-and-method suffix."""

    suffix = f"{re.sub(r'\W', '_', path)}_{method}"
    name = source_id.removesuffix(suffix)
    name = _GENERIC_OPERATION_NAMES.get((path, name), name)
    return _OPERATION_NAMES.get(name, name)


def _pascal(operation_id: str) -> str:
    return "".join(part.capitalize() for part in operation_id.split("_"))


def _name_inline_schemas(operation: dict[str, Any], body_renames: dict[str, str]) -> None:
    """Give bodies and responses short titles generators turn into class names.

    FastAPI titles an untyped response ``Response <Handler> Api <Url> <Method>``
    and a form body ``Body_<handler>_api_<url>_<method>``; generated clients
    otherwise carry those as class and module names. Generators already prefix
    inline schemas with the operation name, so ``Response`` and ``Body`` suffice
    there; shared body components need the operation name to stay unique.
    """

    for content in operation.get("requestBody", {}).get("content", {}).values():
        schema = content.get("schema", {})
        ref = schema.get("$ref", "")
        component = ref.rsplit("/", 1)[-1]
        if component.startswith("Body_"):
            body_renames[component] = f"{_pascal(operation['operationId'])}Body"
        elif not ref:
            schema["title"] = "Body"
    for code, response in operation.get("responses", {}).items():
        if not code.startswith("2"):
            continue
        for content in response.get("content", {}).values():
            schema = content.get("schema", {})
            if "$ref" not in schema and "title" in schema:
                schema["title"] = "Response"


def _rename_components(node: object, renames: dict[str, str]) -> None:
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/schemas/"):
            target = ref.rsplit("/", 1)[-1]
            if target in renames:
                node["$ref"] = f"#/components/schemas/{renames[target]}"
        for value in node.values():
            _rename_components(value, renames)
    elif isinstance(node, list):
        for value in node:
            _rename_components(value, renames)


def _normalize_binary_schemas(node: object) -> None:
    """Express OpenAPI 3.1 byte fields in the form SDK generators understand."""

    if isinstance(node, dict):
        if (
            node.get("type") == "string"
            and node.get("contentMediaType") == "application/octet-stream"
        ):
            node["format"] = "binary"
        for value in node.values():
            _normalize_binary_schemas(value)
    elif isinstance(node, list):
        for value in node:
            _normalize_binary_schemas(value)


def _collapse_nullable_any(node: object) -> None:
    """Write ``anyOf: [{}, {"type": "null"}]`` as ``{}``.

    An empty schema already admits null, and SDK generators (typescript-fetch)
    emit broken converters for an empty schema inside ``anyOf``.
    """

    if isinstance(node, dict):
        variants = node.get("anyOf")
        if (
            isinstance(variants, list)
            and len(variants) == 2
            and {} in variants
            and {"type": "null"} in variants
        ):
            del node["anyOf"]
        for value in node.values():
            _collapse_nullable_any(value)
    elif isinstance(node, list):
        for value in node:
            _collapse_nullable_any(value)


def _referenced_components(node: object) -> set[tuple[str, str]]:
    found: set[tuple[str, str]] = set()
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/components/"):
            parts = ref.split("/")
            if len(parts) == 4:
                found.add((parts[2], parts[3]))
        for value in node.values():
            found.update(_referenced_components(value))
    elif isinstance(node, list):
        for value in node:
            found.update(_referenced_components(value))
    return found


#: The end-user token a signed-in public app's routes require.
END_USER_BEARER_SCHEME = "PublicAppEndUserBearer"


def _customer_tag(path: str) -> str:
    if path.startswith(PUBLIC_APP_PATH_PREFIX):
        return "Public apps"
    if path.startswith("/api/auth/"):
        return "Authentication"
    if "entity-resolution" in path:
        return "Resolution"
    if path.startswith(("/api/app-workspaces", "/api/app-templates")) or "/app-template" in path:
        return "Apps"
    if path.startswith("/api/connectors"):
        return "Connectors"
    if "/library/" in path:
        return "Library"
    if path.startswith(
        ("/api/ontology/functions", "/api/admin/pipelines/")
    ) and not path.startswith("/api/admin/pipelines/branch"):
        return "Automation"
    if "/files/" in path or path.startswith(
        ("/api/spreadsheet-workspaces", "/api/documents", "/api/jobs")
    ):
        return "Data"
    if path.startswith("/api/tables") and "/ontology/" not in path:
        return "Data"
    if "/ontology/tabular/" in path or path.startswith(
        (
            "/api/ontology/",
            "/api/tables/",
            "/api/admin/entity-types",
            "/api/admin/relationship-types",
        )
    ):
        return "Ontology"
    return "Projects"


_ENTERPRISE_MANIFEST_PATH_PREFIXES = (
    "/api/admin/tenant/",
    "/api/scim/",
    "/api/oidc/",
    "/api/saml/",
)


def build_public_openapi(full_spec: dict[str, Any]) -> dict[str, Any]:
    """Select reviewed customer operations and only their reachable components."""
    from backend.core.enterprise_hooks import enterprise_enabled

    enterprise = enterprise_enabled()
    selected_paths: dict[str, Any] = {}
    operation_ids: set[str] = set()
    body_renames: dict[str, str] = {}
    for declaration in public_operations():
        path = declaration["path"]
        method = declaration["method"].lower()
        source_path = full_spec.get("paths", {}).get(path)
        if not isinstance(source_path, dict) or method not in source_path:
            if not enterprise and path.startswith(_ENTERPRISE_MANIFEST_PATH_PREFIXES):
                continue
            raise RuntimeError(f"Public API manifest references missing operation: {method} {path}")
        operation = copy.deepcopy(source_path[method])
        source_id = operation.get("operationId")
        operation_id = _customer_operation_id(path, method, source_id) if source_id else None
        if not operation_id or operation_id in operation_ids:
            raise RuntimeError(f"Public API operationId is missing or duplicated: {method} {path}")
        operation_ids.add(operation_id)
        operation["operationId"] = operation_id
        _name_inline_schemas(operation, body_renames)
        # A public app's routes take its app id or link in the path. Anyone may
        # call an anyone-with-the-link app; a signed-in app requires its user's
        # token from the owner's identity provider, never a Lodge credential.
        public_app = path.startswith(PUBLIC_APP_PATH_PREFIX)
        operation["tags"] = [_customer_tag(path)]
        if public_app:
            operation["security"] = [{}, {END_USER_BEARER_SCHEME: []}]
            operation.setdefault("responses", {})["401"] = {
                "description": (
                    "The app requires its users to sign in, and the request carries no valid "
                    "end-user token. The body names the app's sign-in URL."
                )
            }
        else:
            operation["security"] = [{"ApiKeyBearer": []}]
        operation["x-lodge-required-scopes"] = declaration["scopes"]
        operation["x-lodge-project-scoped"] = path != "/api/auth/me" and not public_app
        if declaration.get("library_destination"):
            operation.setdefault("parameters", []).append(
                {
                    "name": "X-Lodge-Library-Folder",
                    "in": "header",
                    "required": False,
                    "schema": {"type": "string", "format": "uuid"},
                    "description": (
                        "Create new assets in this visible Library folder. Omit for your My files. "
                        "Pipelines create future outputs in the saved pipeline's shared folder."
                    ),
                }
            )
        destination = selected_paths.setdefault(path, {})
        if "parameters" in source_path:
            destination["parameters"] = copy.deepcopy(source_path["parameters"])
        destination[method] = operation

    _collapse_nullable_any(selected_paths)
    source_components = full_spec.get("components", {})
    selected_components: dict[str, dict[str, Any]] = {}
    pending = list(_referenced_components(selected_paths))
    seen: set[tuple[str, str]] = set()
    while pending:
        kind, name = pending.pop()
        if (kind, name) in seen:
            continue
        source = source_components.get(kind, {}).get(name)
        if source is None:
            raise RuntimeError(f"Public OpenAPI has unresolved component: {kind}/{name}")
        seen.add((kind, name))
        copied = copy.deepcopy(source)
        _normalize_binary_schemas(copied)
        _collapse_nullable_any(copied)
        selected_components.setdefault(kind, {})[name] = copied
        pending.extend(_referenced_components(copied) - seen)

    schemas = selected_components.get("schemas", {})
    for old_name, new_name in body_renames.items():
        if new_name in schemas:
            raise RuntimeError(f"Public OpenAPI body name collides with a schema: {new_name}")
        schemas[new_name] = {**schemas.pop(old_name), "title": new_name}
    _rename_components(selected_paths, body_renames)
    _rename_components(selected_components, body_renames)
    # Lodge raises 422 with a plain-string or object ``detail`` as well as
    # FastAPI's validation list; a list-only schema makes generated clients
    # fail to parse the error and lose its message.
    validation_error = schemas.get("HTTPValidationError")
    if validation_error is not None:
        detail = validation_error["properties"]["detail"]
        validation_error["properties"]["detail"] = {
            "title": detail.get("title", "Detail"),
            "anyOf": [
                {key: value for key, value in detail.items() if key != "title"},
                {"type": "string"},
                {"type": "object", "additionalProperties": True},
            ],
        }

    api_key_scheme = source_components.get("securitySchemes", {}).get("ApiKeyBearer")
    if api_key_scheme is None:
        raise RuntimeError("Full OpenAPI is missing ApiKeyBearer")
    selected_components.setdefault("securitySchemes", {})["ApiKeyBearer"] = copy.deepcopy(
        api_key_scheme
    )
    selected_components["securitySchemes"][END_USER_BEARER_SCHEME] = {
        "type": "http",
        "scheme": "bearer",
        "bearerFormat": "JWT",
        "description": (
            "For apps whose users sign in: the user's JWT from the app owner's identity "
            "provider (Supabase, Auth0, Clerk, Firebase, Cognito, any OpenID Connect "
            "provider, or the owner's own backend). Lodge verifies it against the app's "
            "access settings. Never a Lodge API key."
        ),
    }

    selected_tags = {
        tag
        for path_item in selected_paths.values()
        for method, operation in path_item.items()
        if method in _HTTP_METHODS
        for tag in operation.get("tags", [])
    }
    public_spec: dict[str, Any] = {
        "openapi": full_spec["openapi"],
        "info": {
            **copy.deepcopy(full_spec["info"]),
            "title": "Lodge Customer Automation API",
            "description": (
                "Reviewed API-key surface for customer integrations and coding agents. "
                "Each operation declares its required Lodge scopes."
            ),
        },
        "paths": selected_paths,
        "components": selected_components,
    }
    if "servers" in full_spec:
        public_spec["servers"] = copy.deepcopy(full_spec["servers"])
    tags = [tag for tag in full_spec.get("tags", []) if tag.get("name") in selected_tags]
    if tags:
        public_spec["tags"] = copy.deepcopy(tags)
    return public_spec


def register_public_openapi(app: FastAPI) -> None:
    """Serve the reviewed contract and interactive reference outside the full schema."""

    @app.get("/api/public-openapi.json", include_in_schema=False)
    def public_openapi() -> JSONResponse:
        return JSONResponse(build_public_openapi(app.openapi()))

    @app.get("/api/public-docs", include_in_schema=False)
    async def public_docs() -> HTMLResponse:
        return get_swagger_ui_html(
            openapi_url="/api/public-openapi.json",
            title="Lodge Customer Automation API",
        )


__all__ = ["build_public_openapi", "register_public_openapi"]
