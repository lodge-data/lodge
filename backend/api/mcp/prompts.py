"""MCP prompts and resources: Lodge's operating instructions and project setup state.

``lodge_operating_instructions`` serves ``docs/api/coding-agent-prompt.md``,
the same text the coding-agent docs tell people to start an agent with.

``lodge_project_setup`` and the ``lodge://projects/{project_id}/setup``
resource read the project's guided-setup state through the public
``GET /api/projects/{project_id}/setup`` operation, as the caller. They exist
whenever that operation is in the public contract and the caller's key holds
its scopes, and the read goes through the route like any tool call.
"""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from starlette.requests import Request

from backend.api.mcp.annotations import READ_ONLY_ANNOTATIONS
from backend.api.mcp.asgi_call import call_lodge, encode_path
from backend.api.mcp.guidance import default_instructions, topic_instructions
from backend.api.mcp.tools import Tool, UpstreamUnauthorized, visible_to

INSTRUCTIONS_PROMPT = "lodge_operating_instructions"
SETUP_PROMPT = "lodge_project_setup"
INSTRUCTIONS_URI = "lodge://docs/coding-agent-prompt"
SETUP_URI_TEMPLATE = "lodge://projects/{project_id}/setup"
SETUP_PATH = "/api/projects/{project_id}/setup"
_SETUP_URI = re.compile(r"^lodge://projects/([0-9a-fA-F-]{36})/setup$")
_PROMPT_FILE = Path(__file__).resolve().parents[3] / "docs" / "api" / "coding-agent-prompt.md"


class PromptError(ValueError):
    """An unknown prompt or resource, or missing arguments (JSON-RPC -32602)."""


@lru_cache(maxsize=1)
def operating_instructions() -> str:
    """The operating prompt, followed by the app source conventions.

    The prompt file carries the patch formats itself (pinned to the in-app
    agent's ``PATCH_FORMATS`` by a test) so a coding agent reading the file
    has them. The conventions are long and change with the app runtime, so
    they are appended from the same constant the in-app agent's tool uses.
    """

    from backend.core.agent.app_workspace.patch_reference import SOURCE_CONVENTIONS

    prompt = _PROMPT_FILE.read_text(encoding="utf-8").rstrip()
    return (
        f"{default_instructions()}\n\n{prompt}\n\n## App source conventions\n\n{SOURCE_CONVENTIONS}"
    )


# Chat clients such as Claude.ai and ChatGPT let the model call tools but not
# open prompts or resources, so the operating instructions are a tool as well.
INSTRUCTIONS_TOOL = "get_lodge_instructions"
INSTRUCTIONS_TOOL_DEFINITION: dict[str, Any] = {
    "name": INSTRUCTIONS_TOOL,
    "title": "Read Lodge operating instructions",
    "description": (
        "Returns how to operate Lodge safely: the data model, branches, decision cards and the "
        "order of work. Read before advising how Lodge works or making any change. "
        "Pass topic for canonical guidance and explicit reasons product controls are not tools."
    ),
    "inputSchema": {
        "type": "object",
        "properties": {
            "topic": {
                "type": "string",
                "description": (
                    "Optional product guidance topic; "
                    "omit for the operating instructions and topic list."
                ),
            }
        },
        "additionalProperties": False,
    },
    "annotations": READ_ONLY_ANNOTATIONS,
}


def instructions_tool_result(topic: str | None = None) -> dict[str, Any]:
    text = operating_instructions() if topic is None else topic_instructions(topic)
    return {"content": [{"type": "text", "text": text}], "isError": False}


def setup_tool(tools: dict[str, Tool], granted_scopes: list[str] | None) -> Tool | None:
    for tool in tools.values():
        if tool.method == "GET" and tool.path == SETUP_PATH and visible_to(tool, granted_scopes):
            return tool
    return None


def list_prompts(setup: Tool | None) -> list[dict[str, Any]]:
    prompts: list[dict[str, Any]] = [
        {
            "name": INSTRUCTIONS_PROMPT,
            "title": "Lodge operating instructions",
            "description": (
                "How to operate Lodge safely: data model, branches, and the order of work."
            ),
        }
    ]
    if setup is not None:
        prompts.append(
            {
                "name": SETUP_PROMPT,
                "title": "Continue project setup",
                "description": (
                    "The project's setup goal and remaining steps, to work through with the person."
                ),
                "arguments": [
                    {
                        "name": "project_id",
                        "description": "The Lodge project to set up.",
                        "required": True,
                    }
                ],
            }
        )
    return prompts


def list_resources(setup: Tool | None, project_ids: list[str] | None) -> list[dict[str, Any]]:
    resources: list[dict[str, Any]] = [
        {
            "uri": INSTRUCTIONS_URI,
            "name": "coding-agent-prompt",
            "title": "Lodge operating instructions",
            "mimeType": "text/markdown",
        }
    ]
    if setup is not None:
        for project_id in project_ids or []:
            resources.append(
                {
                    "uri": SETUP_URI_TEMPLATE.format(project_id=project_id),
                    "name": f"setup-{project_id}",
                    "title": "Project setup state",
                    "mimeType": "application/json",
                }
            )
    return resources


def list_resource_templates(setup: Tool | None) -> list[dict[str, Any]]:
    if setup is None:
        return []
    return [
        {
            "uriTemplate": SETUP_URI_TEMPLATE,
            "name": "project-setup",
            "title": "Project setup state",
            "description": "Goal, chosen assistant, and the status of each setup step.",
            "mimeType": "application/json",
        }
    ]


async def _setup_state(request: Request, authorization: str, project_id: str) -> str:
    response = await call_lodge(
        request,
        method="GET",
        path=encode_path(SETUP_PATH, {"project_id": project_id}),
        authorization=authorization,
    )
    if response.status == 401:
        raise UpstreamUnauthorized()
    text = response.body.decode("utf-8", errors="replace")
    if response.status >= 400:
        raise PromptError(f"Lodge refused to read setup for project {project_id}: {text}")
    return text


def _setup_message(state: str, tools: dict[str, Tool]) -> str:
    lines = [
        "This is the Lodge project's setup state. Work toward the goal with the person, one step "
        "at a time, and read the lodge_operating_instructions prompt before changing anything.",
        "",
        state,
    ]
    if "create_input_request" in tools:
        lines += [
            "",
            "When you need a decision from the person, create an input request with "
            "create_input_request instead of guessing, and wait for the answer. To connect a data "
            "source, use get_connection_link if available and share the link. Never ask for "
            "passwords, keys or "
            "other credentials in chat; the person enters them in Lodge.",
        ]
    return "\n".join(lines)


async def get_prompt(
    name: str,
    arguments: dict[str, Any],
    *,
    setup: Tool | None,
    tools: dict[str, Tool],
    request: Request,
    authorization: str,
) -> dict[str, Any]:
    if name == INSTRUCTIONS_PROMPT:
        text = operating_instructions()
        description = "Lodge operating instructions"
    elif name == SETUP_PROMPT and setup is not None:
        project_id = str(arguments.get("project_id") or "")
        if not project_id:
            raise PromptError("project_id is required")
        text = _setup_message(await _setup_state(request, authorization, project_id), tools)
        description = "Continue project setup"
    else:
        raise PromptError(f"Unknown prompt {name!r}")
    return {
        "description": description,
        "messages": [{"role": "user", "content": {"type": "text", "text": text}}],
    }


async def read_resource(
    uri: str, *, setup: Tool | None, request: Request, authorization: str
) -> dict[str, Any]:
    if uri == INSTRUCTIONS_URI:
        return {
            "contents": [
                {"uri": uri, "mimeType": "text/markdown", "text": operating_instructions()}
            ]
        }
    match = _SETUP_URI.fullmatch(uri)
    if match is not None and setup is not None:
        state = await _setup_state(request, authorization, match.group(1))
        return {"contents": [{"uri": uri, "mimeType": "application/json", "text": state}]}
    raise PromptError(f"Unknown resource {uri!r}")


__all__ = [
    "INSTRUCTIONS_PROMPT",
    "INSTRUCTIONS_URI",
    "PromptError",
    "SETUP_PROMPT",
    "get_prompt",
    "list_prompts",
    "list_resource_templates",
    "list_resources",
    "operating_instructions",
    "read_resource",
    "setup_tool",
]
