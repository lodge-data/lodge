"""MCP tools generated from Lodge's public API contract.

Every operation in ``backend/api/public_api_manifest.json`` becomes one tool,
named by its public ``operationId``. The input schema is built from the
operation's path, query and header parameters and its request body in the
public OpenAPI document, so a route added to the manifest is a tool on the
next start with no MCP change. A call is replayed in-process through the real
route (``asgi_call.call_lodge``) with the caller's bearer key, so the route's
own authorization decides it.

Argument layout: path, query and header parameters are top-level properties
under their OpenAPI names (headers in snake case); the request body is the
``body`` property; ``lodge_branch_id`` sends ``X-Lodge-Branch-Id`` on project
operations. Multipart file fields take ``{filename, content_base64,
content_type}``.

Public-app routes are excluded: they take an app end user's token, never a
Lodge key, so an agent acting as a Lodge user cannot call them.
"""

from __future__ import annotations

import base64
import binascii
import copy
import json
import uuid
from dataclasses import dataclass, field
from typing import Any

import httpx
from starlette.requests import Request

from backend.api.mcp.annotations import annotations_for, as_listed
from backend.api.mcp.asgi_call import InternalResponse, call_lodge, encode_path
from backend.api.mcp.guidance import APP_SOURCE_WRITES, operation_topic
from backend.core.auth.viewer_principal import PUBLIC_APP_PATH_PREFIX

BODY_ARGUMENT = "body"
BRANCH_ARGUMENT = "lodge_branch_id"
BRANCH_HEADER = "X-Lodge-Branch-Id"

FILE_SCHEMA: dict[str, Any] = {
    "type": "object",
    "description": "A file to upload.",
    "properties": {
        "filename": {"type": "string", "minLength": 1},
        "content_base64": {"type": "string", "description": "The file's bytes, base64-encoded."},
        "content_type": {"type": "string", "description": "MIME type, for example text/csv."},
    },
    "required": ["filename", "content_base64"],
    "additionalProperties": False,
}

_TEXT_TYPES = ("text/", "application/xml", "application/yaml", "application/x-ndjson")


class ToolArgumentError(ValueError):
    """The arguments cannot form a request; reported to the model as a tool error."""


class UpstreamUnauthorized(Exception):
    """The bearer key was refused; the MCP client must re-authenticate."""


@dataclass(frozen=True)
class Parameter:
    argument: str
    location: str  # "path" | "query" | "header"
    wire_name: str
    required: bool


@dataclass(frozen=True)
class Tool:
    name: str
    method: str
    path: str
    scopes: tuple[str, ...]
    project_scoped: bool
    parameters: tuple[Parameter, ...]
    body_content_type: str | None
    body_required: bool
    file_fields: frozenset[str] = field(default_factory=frozenset)
    definition: dict[str, Any] = field(default_factory=dict)


_COMPONENT_PREFIX = "#/components/schemas/"


def _discriminator_mapping(key: str, value: Any) -> dict[str, Any] | None:
    """An OpenAPI discriminator's ``mapping`` (``propertyName`` tells it from a property)."""

    if key != "discriminator" or not isinstance(value, dict) or "propertyName" not in value:
        return None
    mapping = value.get("mapping")
    return mapping if isinstance(mapping, dict) else None


def _component_name(pointer: Any) -> str | None:
    """The component schema a ``$ref`` pointer names, or None for any other pointer."""

    if isinstance(pointer, str) and pointer.startswith(_COMPONENT_PREFIX):
        return pointer.rsplit("/", 1)[-1]
    return None


def _refs(node: Any) -> set[str]:
    """Component schemas a schema names, by ``$ref`` or by discriminator mapping."""

    found: set[str] = set()
    if isinstance(node, dict):
        pointers = [node.get("$ref")]
        for key, value in node.items():
            mapping = _discriminator_mapping(key, value)
            if mapping is not None:
                pointers.extend(mapping.values())
            else:
                found |= _refs(value)
        found |= {name for pointer in pointers if (name := _component_name(pointer))}
    elif isinstance(node, list):
        for value in node:
            found |= _refs(value)
    return found


def _local(pointer: Any) -> Any:
    return pointer.replace(_COMPONENT_PREFIX, "#/$defs/") if isinstance(pointer, str) else pointer


def _rewrite_refs(node: Any) -> Any:
    """Point ``$ref`` and discriminator mappings at the tool schema's own ``$defs``."""

    if isinstance(node, dict):
        rewritten: dict[str, Any] = {}
        for key, value in node.items():
            mapping = _discriminator_mapping(key, value)
            if key == "$ref":
                rewritten[key] = _local(value)
            elif mapping is not None:
                rewritten[key] = {**value, "mapping": {k: _local(v) for k, v in mapping.items()}}
            else:
                rewritten[key] = _rewrite_refs(value)
        return rewritten
    if isinstance(node, list):
        return [_rewrite_refs(value) for value in node]
    return node


def _json_types(
    schema: Any, schemas: dict[str, Any], seen: frozenset[str] = frozenset()
) -> list[str]:
    """The JSON types a schema admits, following ``$ref`` and ``anyOf``/``oneOf`` members.

    Empty when a member says nothing about its type, so the caller never guesses one.
    """

    if not isinstance(schema, dict):
        return []
    declared = schema.get("type")
    if declared is not None:
        return [declared] if isinstance(declared, str) else list(declared)
    if name := _component_name(schema.get("$ref")):
        return [] if name in seen else _json_types(schemas[name], schemas, seen | {name})
    members = schema.get("anyOf") or schema.get("oneOf")
    if not isinstance(members, list):
        return []
    types: list[str] = []
    for member in members:
        member_types = _json_types(member, schemas, seen)
        if not member_types:
            return []
        types += [t for t in member_types if t not in types]
    return types


def _with_type(schema: dict[str, Any], schemas: dict[str, Any]) -> dict[str, Any]:
    """``schema`` with a top-level ``type``. A bare ``$ref`` argument has none, and directory
    reviewers (Claude's connector review) require one on every tool parameter."""

    types = _json_types(schema, schemas)
    if not types or "type" in schema:
        return schema
    return {**schema, "type": types[0] if len(types) == 1 else types}


def _defs_for(schemas: dict[str, Any], roots: Any) -> dict[str, Any]:
    pending, seen = list(_refs(roots)), set()
    while pending:
        name = pending.pop()
        if name in seen:
            continue
        seen.add(name)
        pending.extend(_refs(schemas[name]) - seen)
    return {name: _rewrite_refs(schemas[name]) for name in sorted(seen)}


def _is_binary(schema: Any) -> bool:
    return (
        isinstance(schema, dict)
        and schema.get("type") == "string"
        and (
            schema.get("format") == "binary"
            or schema.get("contentMediaType") == "application/octet-stream"
        )
    )


def _multipart_schema(schema: dict[str, Any], schemas: dict[str, Any]) -> tuple[dict, frozenset]:
    """Replace binary fields of a form body with :data:`FILE_SCHEMA`."""

    resolved = copy.deepcopy(schema)
    ref = resolved.get("$ref")
    if isinstance(ref, str):
        resolved = copy.deepcopy(schemas[ref.rsplit("/", 1)[-1]])
    files: set[str] = set()
    for name, prop in resolved.get("properties", {}).items():
        if _is_binary(prop):
            description = prop.get("description", FILE_SCHEMA["description"])
            resolved["properties"][name] = {**FILE_SCHEMA, "description": description}
            files.add(name)
        elif (
            isinstance(prop, dict) and prop.get("type") == "array" and _is_binary(prop.get("items"))
        ):
            resolved["properties"][name] = {"type": "array", "items": FILE_SCHEMA}
            files.add(name)
    return resolved, frozenset(files)


def _argument_name(location: str, wire_name: str) -> str:
    return wire_name.lower().replace("-", "_") if location == "header" else wire_name


def _build_tool(path: str, method: str, operation: dict[str, Any], schemas: dict[str, Any]) -> Tool:
    project_scoped = bool(operation.get("x-lodge-project-scoped"))
    properties: dict[str, Any] = {}
    required: list[str] = []
    parameters: list[Parameter] = []
    for parameter in operation.get("parameters", []):
        location, wire_name = parameter["in"], parameter["name"]
        if location not in ("path", "query", "header"):
            raise RuntimeError(f"Unsupported parameter location {location} on {method} {path}")
        if location == "header" and wire_name.lower() == BRANCH_HEADER.lower():
            continue  # carried by lodge_branch_id on every project operation
        argument = _argument_name(location, wire_name)
        if argument in properties or argument in (BODY_ARGUMENT, BRANCH_ARGUMENT):
            raise RuntimeError(f"Argument name collision {argument!r} on {method} {path}")
        schema = dict(parameter.get("schema", {}))
        if parameter.get("description") and "description" not in schema:
            schema["description"] = parameter["description"]
        properties[argument] = schema
        is_required = bool(parameter.get("required")) or location == "path"
        if is_required:
            required.append(argument)
        parameters.append(Parameter(argument, location, wire_name, is_required))
    body_content_type: str | None = None
    body_required = False
    files: frozenset[str] = frozenset()
    request_body = operation.get("requestBody")
    if request_body:
        content = request_body.get("content", {})
        if "application/json" in content:
            body_content_type = "application/json"
            properties[BODY_ARGUMENT] = content["application/json"].get("schema", {})
        elif "multipart/form-data" in content:
            body_content_type = "multipart/form-data"
            properties[BODY_ARGUMENT], files = _multipart_schema(
                content["multipart/form-data"].get("schema", {}), schemas
            )
        else:
            raise RuntimeError(f"Unsupported request body {sorted(content)} on {method} {path}")
        body_required = bool(request_body.get("required"))
        if body_required:
            required.append(BODY_ARGUMENT)
    if project_scoped:
        properties[BRANCH_ARGUMENT] = {
            "type": "string",
            "format": "uuid",
            "description": (
                "Work on this project branch instead of Main (sent as X-Lodge-Branch-Id)."
            ),
        }
    properties = {name: _with_type(schema, schemas) for name, schema in properties.items()}
    input_schema: dict[str, Any] = {
        "type": "object",
        "properties": _rewrite_refs(properties),
        "required": required,
        "additionalProperties": False,
    }
    defs = _defs_for(schemas, properties)
    if defs:
        input_schema["$defs"] = defs
    scopes = tuple(operation.get("x-lodge-required-scopes", []))
    summary = (operation.get("summary") or operation["operationId"].replace("_", " ")).strip()
    details = (operation.get("description") or "").strip()
    scope_text = ", ".join(scopes) if scopes else "none"
    upper = method.upper()
    app_style = ""
    if (upper, path) in APP_SOURCE_WRITES:
        app_style = (
            "Use Lodge theme tokens and semantic Tailwind utilities. Declare the packages "
            "you import. Review source_findings after saving and check the rendered app in "
            "light and dark mode before reporting it ready."
        )
    description = "\n\n".join(
        part
        for part in (
            summary,
            app_style,
            details,
            f"Lodge API: {method.upper()} {path}. Required permissions: {scope_text}.",
        )
        if part
    )
    if topic := operation_topic(method, path):
        description += f"\n\nOperating guidance: get_lodge_instructions(topic={topic!r})."
    definition = {
        "name": operation["operationId"],
        "title": summary[:1].upper() + summary[1:],
        "description": description,
        "inputSchema": input_schema,
        "annotations": annotations_for(upper, path),
    }
    return Tool(
        name=operation["operationId"],
        method=upper,
        path=path,
        scopes=scopes,
        project_scoped=project_scoped,
        parameters=tuple(parameters),
        body_content_type=body_content_type,
        body_required=body_required,
        file_fields=files,
        definition=as_listed(definition, scopes),
    )


def build_tools(public_spec: dict[str, Any]) -> dict[str, Tool]:
    schemas = public_spec.get("components", {}).get("schemas", {})
    tools: dict[str, Tool] = {}
    for path, item in public_spec["paths"].items():
        if path.startswith(PUBLIC_APP_PATH_PREFIX) or path == "/api/agent-instructions":
            # Public-app routes take end-user tokens, and /api/agent-instructions
            # mirrors the built-in get_lodge_instructions MCP tool.
            continue
        for method, operation in item.items():
            if method == "parameters" or not isinstance(operation, dict):
                continue
            tool = _build_tool(path, method, operation, schemas)
            if tool.name in tools:
                raise RuntimeError(f"Duplicate MCP tool name {tool.name}")
            tools[tool.name] = tool
    return tools


def visible_to(tool: Tool, granted_scopes: list[str] | None) -> bool:
    """Whether to list the tool: the caller's key holds every scope it needs."""

    return granted_scopes is not None and set(tool.scopes) <= set(granted_scopes)


def _query_value(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, bool):
        return ["true" if value else "false"]
    if isinstance(value, list):
        return [item for entry in value for item in _query_value(entry)]
    if isinstance(value, dict):
        return [json.dumps(value, separators=(",", ":"))]
    return [str(value)]


def _header_value(argument: str, value: Any) -> str:
    """A header value as visible ASCII only, so no argument can add or split headers."""

    text = _query_value(value)[0]
    if not all(0x20 <= ord(ch) < 0x7F for ch in text):
        raise ToolArgumentError(f"{argument} must be printable ASCII text")
    return text


def _form_value(value: Any) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (dict, list)):
        return json.dumps(value, separators=(",", ":"))
    return _query_value(value)[0]


def _multipart(body: Any, files: frozenset[str]) -> tuple[bytes, str]:
    if not isinstance(body, dict):
        raise ToolArgumentError("body must be an object of form fields")
    data: dict[str, Any] = {}
    uploads: list[tuple[str, tuple[str, bytes, str]]] = []
    for name, value in body.items():
        if name in files:
            for item in value if isinstance(value, list) else [value]:
                if not isinstance(item, dict) or not {"filename", "content_base64"} <= set(item):
                    raise ToolArgumentError(
                        f"{name} must be a file object with filename and content_base64"
                    )
                try:
                    content = base64.b64decode(item["content_base64"], validate=True)
                except (binascii.Error, ValueError, TypeError) as exc:
                    raise ToolArgumentError(f"{name}.content_base64 is not valid base64") from exc
                content_type = item.get("content_type") or "application/octet-stream"
                uploads.append((name, (str(item["filename"]), content, str(content_type))))
        elif value is not None:
            data[name] = _form_value(value)
    encoded = httpx.Request("POST", "http://lodge.invalid/", data=data, files=uploads)
    return encoded.read(), encoded.headers["content-type"]


def _result(response: InternalResponse) -> dict[str, Any]:
    is_error = response.status >= 400
    if not response.body:
        text = f"HTTP {response.status}" + ("" if is_error else ": done, no content.")
        return {"content": [{"type": "text", "text": text}], "isError": is_error}
    content_type = response.content_type
    is_text = content_type.startswith(_TEXT_TYPES) or not content_type
    if content_type == "application/json" or content_type.endswith("+json") or is_text:
        text = response.body.decode("utf-8", errors="replace")
    else:
        blob = {
            "type": "resource",
            "resource": {
                "uri": f"lodge://response/{response.status}",
                "mimeType": content_type,
                "blob": base64.b64encode(response.body).decode("ascii"),
            },
        }
        return {"content": [blob], "isError": is_error}
    if is_error:
        text = f"HTTP {response.status}: {text}"
    return {"content": [{"type": "text", "text": text}], "isError": is_error}


async def call_tool(
    tool: Tool, arguments: Any, request: Request, authorization: str
) -> dict[str, Any]:
    """Run ``tool`` as its route and return an MCP ``CallToolResult``."""

    if arguments is None:
        arguments = {}
    if not isinstance(arguments, dict):
        raise ToolArgumentError("arguments must be an object")
    known = {parameter.argument for parameter in tool.parameters}
    known |= {BODY_ARGUMENT} if tool.body_content_type else set()
    known |= {BRANCH_ARGUMENT} if tool.project_scoped else set()
    unknown = sorted(set(arguments) - known)
    if unknown:
        raise ToolArgumentError(f"Unknown arguments: {', '.join(unknown)}")
    path_values: dict[str, Any] = {}
    query: list[tuple[str, str]] = []
    headers: dict[str, str] = {}
    for parameter in tool.parameters:
        value = arguments.get(parameter.argument)
        if value is None:
            if parameter.required:
                raise ToolArgumentError(f"{parameter.argument} is required")
            continue
        if parameter.location == "path":
            path_values[parameter.wire_name] = value
        elif parameter.location == "query":
            query.extend((parameter.wire_name, item) for item in _query_value(value))
        else:
            headers[parameter.wire_name] = _header_value(parameter.argument, value)
    if tool.project_scoped and arguments.get(BRANCH_ARGUMENT):
        try:
            headers[BRANCH_HEADER] = str(uuid.UUID(str(arguments[BRANCH_ARGUMENT])))
        except ValueError as exc:
            raise ToolArgumentError(f"{BRANCH_ARGUMENT} must be a branch id (UUID)") from exc
    body: bytes | None = None
    content_type: str | None = None
    if BODY_ARGUMENT in arguments and tool.body_content_type == "multipart/form-data":
        body, content_type = _multipart(arguments[BODY_ARGUMENT], tool.file_fields)
    elif BODY_ARGUMENT in arguments and tool.body_content_type:
        body = json.dumps(arguments[BODY_ARGUMENT]).encode("utf-8")
        content_type = "application/json"
    elif tool.body_required:
        raise ToolArgumentError("body is required")
    response = await call_lodge(
        request,
        method=tool.method,
        path=encode_path(tool.path, path_values),
        authorization=authorization,
        query=query,
        headers=headers,
        body=body,
        content_type=content_type,
    )
    if response.status == 401:
        raise UpstreamUnauthorized()
    return _result(response)


__all__ = [
    "BODY_ARGUMENT",
    "BRANCH_ARGUMENT",
    "FILE_SCHEMA",
    "Tool",
    "ToolArgumentError",
    "UpstreamUnauthorized",
    "build_tools",
    "call_tool",
    "visible_to",
]
