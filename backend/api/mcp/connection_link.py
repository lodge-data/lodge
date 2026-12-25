"""Direct people to a connector in their project's Connections page."""

from __future__ import annotations

import json
import uuid
from typing import Any
from urllib.parse import urlencode, urlsplit

from backend.api.mcp.annotations import READ_ONLY_ANNOTATIONS
from backend.api.mcp.tools import ToolArgumentError, call_tool, visible_to
from backend.api.oauth.config import public_origin
from backend.core.enterprise_hooks import request_public_origin_async

TOOL_NAME = "get_connection_link"
TOOL_DEFINITION: dict[str, Any] = {
    "name": TOOL_NAME,
    "title": "Get a connection link",
    "description": (
        "Get a link to a specific provider in a project's Connections page. Share it with "
        "the person so they can connect in Lodge; never ask for credentials in chat. "
        "Afterward, inspect the project's connections and verify the access needed for the work."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "project_id": {"type": "string", "format": "uuid"},
            "connector_type": {"type": "string"},
        },
        "required": ["project_id", "connector_type"],
        "additionalProperties": False,
    },
    "annotations": READ_ONLY_ANNOTATIONS,
}


def _tools(call: Any) -> tuple[Any, Any]:
    return call.tools.get("list_projects"), call.tools.get("get_connector_type")


def available(call: Any) -> bool:
    return all(tool is not None and visible_to(tool, call.granted_scopes) for tool in _tools(call))


async def connection_link(call: Any, arguments: Any) -> dict[str, Any]:
    if not isinstance(arguments, dict) or set(arguments) != {"project_id", "connector_type"}:
        raise ToolArgumentError("project_id and connector_type are required")
    try:
        project_id = str(uuid.UUID(str(arguments["project_id"])))
    except (ValueError, TypeError):
        raise ToolArgumentError("project_id must be a UUID") from None
    connector_type = arguments["connector_type"]
    if not isinstance(connector_type, str) or not connector_type or len(connector_type) > 64:
        raise ToolArgumentError("connector_type must name a registered connector")
    if not available(call):
        raise ToolArgumentError("This connection cannot read projects and connector types.")
    projects_tool, type_tool = _tools(call)
    projects = await call_tool(projects_tool, {}, call.request, call.authorization)
    if projects.get("isError"):
        return projects
    try:
        rows = json.loads(projects["content"][0]["text"])
        if not isinstance(rows, list) or not any(str(row.get("id")) == project_id for row in rows):
            raise ValueError
    except (KeyError, TypeError, ValueError, AttributeError, IndexError):
        raise ToolArgumentError("Project is not visible to this connection.") from None
    spec = await call_tool(
        type_tool, {"connector_type": connector_type}, call.request, call.authorization
    )
    if spec.get("isError"):
        return spec
    origin = await request_public_origin_async(call.request) or public_origin()
    try:
        parsed = urlsplit(origin)
        _ = parsed.port
    except ValueError:
        raise ToolArgumentError("The Lodge frontend address is not configured correctly.") from None
    if (
        parsed.scheme not in {"http", "https"}
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.query
        or parsed.fragment
    ):
        raise ToolArgumentError("The Lodge frontend address is not configured correctly.")
    page = f"/projects/{project_id}/connections?{urlencode({'type': connector_type})}"
    query = urlencode({"agent": "closed", "page": page})
    url = f"{origin.rstrip('/')}/projects/{project_id}/research?{query}"
    return {"content": [{"type": "text", "text": json.dumps({"url": url})}], "isError": False}
