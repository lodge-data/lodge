"""Create an authenticated app preview link after checking the caller's access."""

from __future__ import annotations

import json
import uuid
from typing import Any
from urllib.parse import urlencode, urlsplit

from backend.api.mcp.annotations import READ_ONLY_ANNOTATIONS
from backend.api.mcp.tools import ToolArgumentError, call_tool, visible_to
from backend.api.oauth.config import public_origin
from backend.modules.app_workspaces.run_path import app_run_path, app_view_as_path

TOOL_NAME = "get_app_preview_link"
MAX_VIEW_AS = 200
TOOL_DEFINITION: dict[str, Any] = {
    "name": TOOL_NAME,
    "title": "Get a link to the app",
    "description": (
        "Return a direct authenticated link to an app workspace after checking access. "
        "Pass the exact branch when previewing a test version; this requires project-read access. "
        "To open it as someone else sees it, pass view_as with the person's name as they or the "
        "person asking wrote it: the link starts a read-only View as session for the signed-in "
        "administrator who opens it, and is refused for anyone not allowed to view as others. "
        "Share the link with the "
        "person and say whether it is a test or the project version; it does not publish the app "
        "or establish that the app is ready."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "project_id": {"type": "string", "format": "uuid"},
            "workspace_id": {"type": "string", "format": "uuid"},
            "branch_id": {"type": "string", "format": "uuid"},
            "view_as": {
                "type": "string",
                "minLength": 1,
                "maxLength": MAX_VIEW_AS,
                "description": (
                    "The person to view the app as: their name, or user:<id> or guest:<id>. "
                    "A guest opens the published app, which has no test version."
                ),
            },
        },
        "required": ["project_id", "workspace_id"],
        "additionalProperties": False,
    },
    "annotations": READ_ONLY_ANNOTATIONS,
}


def _read_tool(call: Any) -> Any:
    return next(
        (
            t
            for t in call.tools.values()
            if t.method == "GET" and t.path == "/api/app-workspaces/{workspace_id}"
        ),
        None,
    )


def available(call: Any) -> bool:
    tool = _read_tool(call)
    return tool is not None and visible_to(tool, call.granted_scopes)


async def preview_link(call: Any, arguments: Any) -> dict[str, Any]:
    if (
        not isinstance(arguments, dict)
        or not {"project_id", "workspace_id"} <= set(arguments)
        or set(arguments) - {"project_id", "workspace_id", "branch_id", "view_as"}
    ):
        raise ToolArgumentError("project_id and workspace_id are required")
    try:
        project_id = str(uuid.UUID(str(arguments["project_id"])))
        workspace_id = str(uuid.UUID(str(arguments["workspace_id"])))
        branch_id = (
            str(uuid.UUID(str(arguments["branch_id"]))) if "branch_id" in arguments else None
        )
    except (ValueError, TypeError):
        raise ToolArgumentError("project_id, workspace_id, and branch_id must be UUIDs") from None
    view_as = arguments.get("view_as")
    if view_as is not None:
        view_as = view_as.strip() if isinstance(view_as, str) else ""
        if not 0 < len(view_as) <= MAX_VIEW_AS:
            raise ToolArgumentError("view_as must name one person")
    tool = _read_tool(call)
    if tool is None or not visible_to(tool, call.granted_scopes):
        raise ToolArgumentError("This connection cannot read apps.")
    params = {"workspace_id": workspace_id}
    if branch_id:
        branch_tool = next(
            (
                t
                for t in call.tools.values()
                if t.method == "GET" and t.path == "/api/admin/pipelines/branches"
            ),
            None,
        )
        if branch_tool is None or not visible_to(branch_tool, call.granted_scopes):
            raise ToolArgumentError(
                "This connection needs project-read access to verify the test version."
            )
        branches = await call_tool(
            branch_tool, {"project_id": project_id}, call.request, call.authorization
        )
        if branches.get("isError"):
            return branches
        try:
            rows = json.loads(branches["content"][0]["text"])
            if not isinstance(rows, list) or not any(
                isinstance(row, dict)
                and str(row.get("id")) == branch_id
                and str(row.get("project_id")) == project_id
                and row.get("status") == "active"
                for row in rows
            ):
                raise ValueError
        except (KeyError, TypeError, ValueError, IndexError):
            raise ToolArgumentError("Test version is not visible in this project.") from None
        if not tool.project_scoped:
            raise ToolArgumentError("This connection cannot read an app on a branch.")
        params["lodge_branch_id"] = branch_id
    result = await call_tool(tool, params, call.request, call.authorization)
    if result.get("isError"):
        return result
    try:
        payload = json.loads(result["content"][0]["text"])
        if str(uuid.UUID(str(payload["project_id"]))) != project_id:
            raise ValueError
    except (KeyError, TypeError, ValueError, IndexError):
        raise ToolArgumentError("App is not visible in this project.") from None
    origin = public_origin()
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
    query = {"branch": branch_id or "main"}
    if view_as:
        path = app_view_as_path(project_id, workspace_id)
        query["as"] = view_as
    else:
        path = app_run_path(project_id, workspace_id)
    link = f"{origin}{path}?{urlencode(query)}"
    return {
        "content": [
            {
                "type": "text",
                "text": json.dumps(
                    {
                        "url": link,
                        "version": "test" if branch_id else "main",
                        "name": payload.get("name"),
                        **({"view_as": view_as} if view_as else {}),
                    }
                ),
            }
        ],
        "isError": False,
    }
