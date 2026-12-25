"""Browser-safe adapter over the agent's executable capability contract."""

from __future__ import annotations

import uuid
from typing import Any

from backend.core.agent.capability_catalog import CapabilityCatalog
from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.model_inference_tool import InferModelTool
from backend.core.agent.ontology_query_tool import QueryOntologyTool
from backend.core.agent.spreadsheet import QuerySpreadsheetWorkspaceTool
from backend.core.agent.tool_authority import domain_allows
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import resolve_project_authz
from backend.modules.app_workspaces.capability_names import (
    APP_WORKSPACE_CAPABILITY_NAMES,
    APP_WORKSPACE_MUTATION_CAPABILITY_NAMES,
)

#: Agent-only arguments. App code never names a project or lists the person's other
#: projects: it reads the project it was captured in, as the signed-in user.
APP_HIDDEN_ARGUMENTS = {"query_ontology": frozenset({"project_id", "list_readable_projects"})}


def build_app_capability_catalog(
    session_factory: Any,
    project_id: uuid.UUID,
    *,
    user_id: uuid.UUID,
    auth_user: AuthUser,
) -> CapabilityCatalog:
    """Construct the explicit read-only capability surface for one app request."""

    with session_factory() as session:
        authz = resolve_project_authz(session, project_id, auth_user)
    capabilities = authz.capabilities if authz is not None else frozenset()
    tools = [
        QueryOntologyTool(
            session_factory,
            project_id,
            user_id=user_id,
            auth_user=auth_user,
        ),
        QuerySpreadsheetWorkspaceTool(
            session_factory,
            project_id,
            user_id=user_id,
            auth_user=auth_user,
        ),
        InferModelTool(
            session_factory,
            project_id,
            user_id=user_id,
            auth_user=auth_user,
        ),
    ]
    return CapabilityCatalog(
        [tool for tool in tools if domain_allows(tool, capabilities)],
        app_workspace_allowlist=APP_WORKSPACE_CAPABILITY_NAMES,
        app_workspace_mutation_allowlist=APP_WORKSPACE_MUTATION_CAPABILITY_NAMES,
        hidden_arguments=APP_HIDDEN_ARGUMENTS,
    )


async def call_app_capability(
    catalog: CapabilityCatalog,
    *,
    name: str,
    arguments: dict[str, Any],
    user_id: uuid.UUID,
) -> Any:
    """Invoke the same tool object the agent shell invokes, under app identity."""

    tool = catalog.resolve(name)
    catalog.check_arguments(name, arguments)
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=None,
            model_id=None,
            tool_name=name,
            tool_call_id=f"app-{uuid.uuid4().hex}",
            turn_index=None,
            user_id=user_id,
            permission_mode="deny",
        )
    )
    return await tool.execute(arguments)


__all__ = [
    "APP_HIDDEN_ARGUMENTS",
    "APP_WORKSPACE_CAPABILITY_NAMES",
    "APP_WORKSPACE_MUTATION_CAPABILITY_NAMES",
    "build_app_capability_catalog",
    "call_app_capability",
]
