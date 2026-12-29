"""JSON-RPC handling for the MCP endpoint (handshake protocol revisions).

Lodge serves the initialize-handshake revisions of MCP (2025-03-26,
2025-06-18, 2025-11-25) statelessly: every POST carries one JSON-RPC message
and gets one JSON response, with no session id and no server-sent stream.
Clients built for the per-request revision (2026-07-28) probe with
``server/discover`` first; the method-not-found answer makes them fall back
to the handshake, as that revision's negotiation defines.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property
from typing import Any

from fastapi import FastAPI
from starlette.requests import Request

from backend.api.mcp import app_preview, connection_link, guidance, prompts, work_progress
from backend.api.mcp.annotations import as_listed
from backend.api.mcp.tools import Tool, ToolArgumentError, build_tools, call_tool, visible_to
from backend.api.oauth.config import grantable_scopes, scope_descriptions
from backend.api.public_openapi import build_public_openapi
from backend.config import settings

SUPPORTED_PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26")
LATEST_PROTOCOL_VERSION = SUPPORTED_PROTOCOL_VERSIONS[0]

PARSE_ERROR = -32700
INVALID_REQUEST = -32600
METHOD_NOT_FOUND = -32601
INVALID_PARAMS = -32602


class RpcError(Exception):
    def __init__(self, code: int, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def tool_catalog(app: FastAPI) -> dict[str, Tool]:
    """The tools for this process, built once from the public OpenAPI document."""

    cached = getattr(app.state, "lodge_mcp_tools", None)
    if cached is None:
        cached = build_tools(build_public_openapi(app.openapi()))
        app.state.lodge_mcp_tools = cached
    return cached


@dataclass
class McpCall:
    """One MCP request: the HTTP request, the bearer, and the caller (from ``/api/auth/me``)."""

    request: Request
    authorization: str
    principal: dict[str, Any] = field(default_factory=dict)

    @property
    def granted_scopes(self) -> list[str] | None:
        return self.principal.get("granted_scopes")

    @property
    def project_ids(self) -> list[str] | None:
        return self.principal.get("granted_project_ids")

    @property
    def tools(self) -> dict[str, Tool]:
        return tool_catalog(self.request.app)

    @cached_property
    def setup(self) -> Tool | None:
        return prompts.setup_tool(self.tools, self.granted_scopes)


def _unapproved(call: McpCall) -> str:
    """Name the permissions this connection lacks that a fresh approval would include.

    A connection keeps the permissions approved when it was made; a refresh never
    adds one. So a connection approved before a permission was offered (or with
    it unchecked) cannot use it, and its tool stays hidden. Saying so lets the
    agent tell the person exactly how to get it instead of guessing.
    """

    granted = set(call.granted_scopes or [])
    missing = [scope for scope in grantable_scopes() if scope not in granted]
    if not missing:
        return ""
    descriptions = scope_descriptions()
    listed = "; ".join(f"{scope} ({descriptions[scope]})" for scope in missing)
    return (
        f" This connection does not include: {listed}. Tools that need them are not listed. "
        "If the person wants them: for an app connected through Lodge's approval screen, "
        "they reconnect the app and approve again; for an API key, they issue a key with "
        "those permissions in Lodge. Their own role still decides what each one can do."
    )


# The modeling rules a chat client most often breaks, in the connect-time text
# because a client may never call the instructions tool.
_DATA_RULES = (
    "Data rules: facts that change over time (location, role, employer, status, term, "
    "coordinates) are dated, written with valid_from/valid_to or as timeseries "
    "observations, never as one flat value. Before writing, look at how existing records "
    "of the same type hold these facts and write new records the same way. valid_from is "
    "when the fact began to hold in the world, from the source or from research; "
    "observed_at is when the source was read. Never use the research time as valid_from. "
    "Every property is declared on its type with temporal true or false: ask whether its "
    "value can differ for the same record on two different dates. Lodge refuses these "
    "misrepresentations: a flat value for a time-varying property, a valid_from equal to "
    "observed_at, an undeclared property, a new property that does not state temporal, a "
    "flat value replacing a different one without naming it in corrects (a correction of a "
    "mistake; a fact that changed over time goes through record_entity_property_change, "
    "which keeps the old value), and a second record with an "
    "existing record's name and no identifiers. "
    "Associations between records are relationships with valid_from/valid_to, not text "
    "properties. Never invent or default a date; if the source and research give none, "
    "ask with a decision card."
)

_PROJECT_CREDENTIAL_NOTE = (
    "Lodge deliberately suppresses global administrator authority for project-scoped "
    "credentials. This flag does not establish whether the human account is an "
    "administrator outside this connection. Do not tell the person they are not an "
    "administrator from this value. "
)


# Chat clients keep only the start of this text: Claude clients cut it at 2,048
# characters. So it opens with what an agent must not miss (read the topics,
# the app rules, the data rules) and keeps the rest, which the topics repeat,
# after that budget.
CONNECT_TEXT_BUDGET = 2048


def _instructions(call: McpCall) -> str:
    who = call.principal.get("display_name") or call.principal.get("email") or "this account"
    projects = call.project_ids
    if projects is not None:
        reach = (
            (
                f"You act as {who}, with their permissions, only in project "
                f"{', '.join(str(p) for p in projects)}."
            )
            if projects
            else f"You act as {who}; this credential has no approved projects."
        )
        credential_note = " " + _PROJECT_CREDENTIAL_NOTE.rstrip()
    else:
        reach = (
            f"You act as {who}, with their permissions, across every project they can open in "
            "their organization. Before changing anything, call list_my_projects and use the "
            "project the person has clearly identified. Ask only if the project is still "
            "ambiguous, or create one with create_project when they ask."
        )
        credential_note = ""
    return (
        f"Lodge MCP server. {reach} "
        f"Read {prompts.INSTRUCTIONS_TOOL} before advising how Lodge works or making changes. "
        "Its learn topic has the video for where-to-start and how-to questions. "
        "Before writing app source, read its apps topic: the rules Lodge's app agent "
        "builds by, including Lodge's map (EmbeddedNetworkPane) for maps and graphs, "
        "modal dialogs for record detail and lean reads with visible errors. "
        "Change apps on a new branch; answer with get_app_preview_link. "
        f"{_DATA_RULES} "
        "The listed tools are the permissions the person approved; "
        "they never exceed what the person's own role allows. "
        "Read the platform topic before building a feature into an app or telling the person "
        "where to click: Lodge already provides the project chat beside every app and other "
        "built-in features, and the topic links to the exact page. "
        "A missing tool does not mean a product capability is absent; its topics explain "
        "My files, roles, access policies and signed-in published apps. When a choice belongs "
        "to the person, post a decision card (create_input_request) and wait for the answer "
        "instead of guessing. Tools mirror Lodge's public API; pass lodge_branch_id to work on "
        "a branch instead of Main. "
        "Keep assets organized in existing, meaningful Library folders. Read the library topic, "
        "choose the intended shared or personal folder, and use x_lodge_library_folder when "
        "creating assets. Preview moves; get the person's approval before changing their audience. "
        "For a requested outcome, carry the work through governed connections, ingestion, "
        "mapping, source-aware resolution, refresh and verification. Give plain-language "
        "progress based on actual job states, distinguish waiting from finished, and ask the "
        "person only for necessary decisions or sign-in. "
        "When available, use get_connection_link to send the person to the provider in "
        "Connections; "
        "do not create a connection decision card. "
        "Call watch_lodge_work with the exact jobs you started to show their live progress "
        "in clients that support interactive views; update the list as the work changes. "
        "When available, use get_app_preview_link to give the person a link to the correct "
        "app version; "
        "never guess where to find it or imply a test version is published. "
        "When they ask to see an app, on a branch or as someone else, look up the ids yourself "
        "and answer with that one link instead of steps to click through. "
        "A running or queued job is not a ready app; "
        "do not promise continuation when the client cannot provide it."
        f"{credential_note}{_unapproved(call)}"
    )


def _credential_context(call: McpCall) -> str:
    email = call.principal.get("email") or "not reported"
    restricted = call.project_ids is not None
    return (
        f"## This connection\n\nAuthenticated account: {email}. "
        f"Project-restricted credential: {'yes' if restricted else 'no'}. "
        f"Effective is_admin: {str(bool(call.principal.get('is_admin'))).lower()}. "
        + (_PROJECT_CREDENTIAL_NOTE if restricted else "")
        + "Credential scopes narrow actions; they do not change account identity. "
        "Use returned resource permissions for what this connection may do." + _unapproved(call)
    )


def _initialize(call: McpCall, params: dict[str, Any]) -> dict[str, Any]:
    requested = params.get("protocolVersion")
    version = requested if requested in SUPPORTED_PROTOCOL_VERSIONS else LATEST_PROTOCOL_VERSION
    return {
        "protocolVersion": version,
        "capabilities": {
            "tools": {"listChanged": False},
            "prompts": {"listChanged": False},
            "resources": {"listChanged": False, "subscribe": False},
        },
        "serverInfo": {"name": "lodge", "title": "Lodge", "version": settings.api_version},
        "instructions": _instructions(call),
    }


async def _tools_call(call: McpCall, params: dict[str, Any]) -> dict[str, Any]:
    name = params.get("name")
    if name == connection_link.TOOL_NAME:
        try:
            return await connection_link.connection_link(call, params.get("arguments"))
        except ToolArgumentError as exc:
            return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    if name == app_preview.TOOL_NAME:
        try:
            return await app_preview.preview_link(call, params.get("arguments"))
        except ToolArgumentError as exc:
            return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    if name == work_progress.TOOL_NAME:
        try:
            return await work_progress.watch(call, params.get("arguments"))
        except ToolArgumentError as exc:
            return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    if name == prompts.INSTRUCTIONS_TOOL:
        arguments = params.get("arguments", {})
        if not isinstance(arguments, dict) or set(arguments) - {"topic"}:
            raise RpcError(
                INVALID_PARAMS, "Instructions arguments must contain only optional topic"
            )
        topic = arguments.get("topic")
        if "topic" in arguments and not isinstance(topic, str):
            raise RpcError(INVALID_PARAMS, "topic must be a string")
        try:
            result = prompts.instructions_tool_result(topic)
            result["content"].append({"type": "text", "text": _credential_context(call)})
            return result
        except ValueError as exc:
            raise RpcError(INVALID_PARAMS, str(exc)) from exc
    tool = call.tools.get(name) if isinstance(name, str) else None
    if tool is None:
        raise RpcError(INVALID_PARAMS, f"Unknown tool: {name}")
    try:
        result = await call_tool(tool, params.get("arguments"), call.request, call.authorization)
    except ToolArgumentError as exc:
        return {"content": [{"type": "text", "text": str(exc)}], "isError": True}
    if (tool.method, tool.path) in guidance.APP_SOURCE_WRITES and not result["isError"]:
        result["content"].append({"type": "text", "text": guidance.app_rules_for_write()})
    return result


async def _prompts_get(call: McpCall, params: dict[str, Any]) -> dict[str, Any]:
    arguments = params.get("arguments") or {}
    if not isinstance(arguments, dict):
        raise RpcError(INVALID_PARAMS, "arguments must be an object")
    return await prompts.get_prompt(
        str(params.get("name") or ""),
        arguments,
        setup=call.setup,
        tools=call.tools,
        request=call.request,
        authorization=call.authorization,
    )


async def _resources_read(call: McpCall, params: dict[str, Any]) -> dict[str, Any]:
    if params.get("uri") == work_progress.RESOURCE_URI:
        return work_progress.resource()
    return await prompts.read_resource(
        str(params.get("uri") or ""),
        setup=call.setup,
        request=call.request,
        authorization=call.authorization,
    )


def _hand_written_tools(call: McpCall) -> list[dict[str, Any]]:
    return [
        prompts.INSTRUCTIONS_TOOL_DEFINITION,
        work_progress.TOOL_DEFINITION,
        *([app_preview.TOOL_DEFINITION] if app_preview.available(call) else []),
        *([connection_link.TOOL_DEFINITION] if connection_link.available(call) else []),
    ]


async def _dispatch(call: McpCall, method: str, params: dict[str, Any]) -> dict[str, Any]:
    match method:
        case "initialize":
            return _initialize(call, params)
        case "ping":
            return {}
        case "tools/list":
            granted = call.granted_scopes
            listed = [t.definition for t in call.tools.values() if visible_to(t, granted)]
            return {
                "tools": [
                    *(as_listed(definition) for definition in _hand_written_tools(call)),
                    *listed,
                ]
            }
        case "tools/call":
            return await _tools_call(call, params)
        case "prompts/list":
            return {"prompts": prompts.list_prompts(call.setup)}
        case "prompts/get":
            return await _prompts_get(call, params)
        case "resources/list":
            return {
                "resources": [
                    *prompts.list_resources(call.setup, call.project_ids),
                    work_progress.RESOURCE,
                ]
            }
        case "resources/templates/list":
            return {"resourceTemplates": prompts.list_resource_templates(call.setup)}
        case "resources/read":
            return await _resources_read(call, params)
    raise RpcError(METHOD_NOT_FOUND, f"Method not found: {method}")


async def handle_request(call: McpCall, message: dict[str, Any]) -> dict[str, Any]:
    """Answer one JSON-RPC request with a response object (result or error)."""

    request_id = message.get("id")
    params = message.get("params") or {}
    try:
        if not isinstance(params, dict):
            raise RpcError(INVALID_PARAMS, "params must be an object")
        result = await _dispatch(call, message["method"], params)
    except RpcError as exc:
        return rpc_error(request_id, exc.code, exc.message)
    except prompts.PromptError as exc:
        return rpc_error(request_id, INVALID_PARAMS, str(exc))
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def is_request(message: dict[str, Any]) -> bool:
    return (
        isinstance(message.get("method"), str)
        and "id" in message
        and (isinstance(message["id"], (str, int)) and not isinstance(message["id"], bool))
    )


def rpc_error(request_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


__all__ = [
    "INVALID_REQUEST",
    "LATEST_PROTOCOL_VERSION",
    "McpCall",
    "PARSE_ERROR",
    "SUPPORTED_PROTOCOL_VERSIONS",
    "handle_request",
    "is_request",
    "rpc_error",
    "tool_catalog",
]
