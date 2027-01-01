"""Build the governed shell SDK and model-facing tool manifest."""

import uuid
from functools import partial

from backend.core.agent.authorized_tools import agent_principal, shell_authorized
from backend.core.agent.context_visibility import visible_agent_context
from backend.core.agent.contracts import Tool
from backend.core.agent.delegation import resolve_agent_delegation
from backend.core.agent.run_python.input_staging import stage_conversation_inputs
from backend.core.agent.shell_runtime.factory import build_agent_shell
from backend.core.auth.base import AuthUser
from backend.core.auth.database_principal import database_principal
from backend.core.embeddings.base import EmbeddingProvider
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.vectors.base import VectorStore


def build_agent_context(
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    embedder: EmbeddingProvider | None,
    vectors: VectorStore | None,
    session_factory,
    conversation_id: uuid.UUID | None = None,
    active_workspaces: list[str] | None = None,
    active_workspace_id: str | None = None,
    active_workspace_kind: str | None = None,
    auth_user: AuthUser | None = None,
    request_text: str | None = None,
    allow_goal_creation: bool = True,
    goal_tools_visible: bool = True,
    model_admission=None,
) -> tuple[list[Tool], list[dict]]:
    """Build model context through the validated initiating principal's reads."""
    with session_factory() as session:
        caller = agent_principal(session, user_id, auth_user)
    with (
        tenant_scope(caller.tenant_id),
        principal_scope(database_principal(caller)),
    ):
        return _build_agent_context(
            project_id=project_id,
            user_id=user_id,
            embedder=embedder,
            vectors=vectors,
            session_factory=session_factory,
            conversation_id=conversation_id,
            active_workspaces=active_workspaces,
            active_workspace_id=active_workspace_id,
            active_workspace_kind=active_workspace_kind,
            auth_user=caller,
            request_text=request_text,
            allow_goal_creation=allow_goal_creation,
            goal_tools_visible=goal_tools_visible,
            model_admission=model_admission,
        )


def _build_agent_context(
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    embedder: EmbeddingProvider | None,
    vectors: VectorStore | None,
    session_factory,
    conversation_id: uuid.UUID | None = None,
    active_workspaces: list[str] | None = None,
    active_workspace_id: str | None = None,
    active_workspace_kind: str | None = None,
    auth_user: AuthUser | None = None,
    request_text: str | None = None,
    allow_goal_creation: bool = True,
    goal_tools_visible: bool = True,
    model_admission=None,
) -> tuple[list[Tool], list[dict]]:
    """Build the generated project SDK and small model-facing shell kernel.

    Workspace arguments remain for non-chat compatibility callers. Research
    chat deliberately leaves them unset so whatever is open in the UI cannot
    redefine the task or silently select a mutation target.
    """
    from backend.core.agent.context import build_tool_registry

    registry, data_sources = build_tool_registry(
        project_id,
        user_id,
        conversation_id if conversation_id is not None else uuid.uuid4(),
        embedder,
        vectors,
        session_factory,
        active_workspace_id=active_workspace_id,
        active_workspace_kind=active_workspace_kind,
        auth_user=auth_user,
        model_admission=model_admission,
    )
    auth_user, visible_names, data_sources = visible_agent_context(
        session_factory, project_id, user_id, auth_user, registry, data_sources
    )
    capabilities = registry.all_tools
    if not allow_goal_creation:
        capabilities = [tool for tool in capabilities if tool.name() != "create_goal"]
    if not goal_tools_visible:
        capabilities = [
            tool for tool in capabilities if tool.name() not in {"get_goal", "update_goal"}
        ]
    allowed_tool_names: frozenset[str] | None = None
    delegation = resolve_agent_delegation(
        session_factory=session_factory,
        project_id=project_id,
        auth_user=auth_user,
        tools=capabilities,
    )
    if delegation is not None:
        allowed_tool_names = delegation.tool_names & visible_names
        capabilities = [tool for tool in capabilities if tool.name() in allowed_tool_names]
    shell = (
        build_agent_shell(
            conversation_id=(conversation_id if conversation_id is not None else uuid.uuid4()),
            capabilities=capabilities,
            authorize=partial(
                shell_authorized, session_factory, project_id, auth_user, conversation_id
            ),
            input_stager=partial(
                stage_conversation_inputs,
                session_factory=session_factory,
                project_id=project_id,
                user_or_id=auth_user,
                conversation_id=conversation_id if conversation_id is not None else uuid.uuid4(),
            ),
        )
        if delegation is None or delegation.shell_allowed
        else None
    )
    return registry.shell_manifest(
        shell,
        allow_goal_creation=allow_goal_creation,
        goal_tools_visible=goal_tools_visible,
        allowed_tool_names=allowed_tool_names,
        limited_by_data_access=delegation is not None and delegation.limited_by_data_access,
    ), data_sources
