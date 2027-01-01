"""Capability-derived boundaries for the model-facing agent runtime."""

from __future__ import annotations

import uuid
from dataclasses import dataclass

from backend.core.agent.contracts import Tool
from backend.core.agent.tool_authority import domain_allows
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import resolve_project_authz
from backend.models.projects.projects import Project
from backend.modules.permissions.unrestricted_reads import caller_misses_only_private_items

_KERNEL_TOOLS = frozenset(
    {
        "get_goal",
        "create_goal",
        "update_goal",
        "update_plan",
        "await_background_work",
        "load_skill",
    }
)
_WEB_TOOLS = frozenset(
    {
        "web_search",
        "firecrawl_search",
        "firecrawl_map",
        "firecrawl_scrape",
        "firecrawl_extract",
        "read_reddit_thread",
        "inspect_web_image",
    }
)
# Tools that read only through governed, per-record admission. A caller the
# project restricts by more than other people's private items is limited to these.
_PARTIAL_VISIBILITY_TOOLS = (
    _KERNEL_TOOLS
    | _WEB_TOOLS
    | {
        "get_project_overview",
        "query_ontology",
        "search_project_assets",
        "query_project_sql",
    }
)


@dataclass(frozen=True)
class AgentDelegation:
    shell_allowed: bool
    tool_names: frozenset[str]
    #: Tools the caller's role allows were withheld because of a data access rule.
    limited_by_data_access: bool = False


def delegated_agent_tool_names(
    tools: list[Tool], caller_capabilities: frozenset[str]
) -> frozenset[str]:
    """Intersect the registry with the caller's agent authority."""

    allow_read = "agent.tool.read" in caller_capabilities
    allow_write = "agent.tool.write" in caller_capabilities
    allow_web = "agent.web.use" in caller_capabilities

    def grade_allows(tool: Tool) -> bool:
        declared = tool.delegation_capabilities()
        if declared is not None:
            # The tool's own domain authority replaces the blanket write grant;
            # the caller must still be allowed to use agent tools at all.
            return (
                domain_allows(tool, caller_capabilities)
                and (allow_read or allow_write)
                and bool(declared & caller_capabilities)
            )
        return domain_allows(tool, caller_capabilities) and (
            allow_read if tool.is_read_only() else allow_write
        )

    return frozenset(
        tool.name()
        for tool in tools
        if tool.name() in _KERNEL_TOOLS
        or (grade_allows(tool) and (tool.name() not in _WEB_TOOLS or allow_web))
    )


def resolve_agent_delegation(
    *,
    session_factory,
    project_id: uuid.UUID,
    auth_user: AuthUser | object | None,
    tools: list[Tool],
) -> AgentDelegation | None:
    """Resolve model-visible tools and shell access without changing admin defaults."""

    if auth_user is None:
        return None
    caller = (
        auth_user
        if isinstance(auth_user, AuthUser)
        else AuthUser(
            user_id=str(getattr(auth_user, "id")),
            email=str(getattr(auth_user, "email", "")),
            display_name=str(getattr(auth_user, "display_name", "")),
            is_admin=bool(getattr(auth_user, "is_admin", False)),
            tenant_id=getattr(auth_user, "tenant_id", None),
        )
    )
    with session_factory() as session:
        authz = resolve_project_authz(session, project_id, caller)
        capabilities = authz.capabilities if authz is not None else frozenset()
        project = session.get(Project, project_id)
        row_security_suffices = project is not None and caller_misses_only_private_items(
            session, project, caller
        )
    tool_names = delegated_agent_tool_names(tools, capabilities)
    limited = not row_security_suffices and not tool_names <= _PARTIAL_VISIBILITY_TOOLS
    if limited:
        tool_names &= _PARTIAL_VISIBILITY_TOOLS
    return AgentDelegation(
        shell_allowed="agent.shell.use" in capabilities,
        tool_names=tool_names,
        limited_by_data_access=limited,
    )


__all__ = [
    "AgentDelegation",
    "delegated_agent_tool_names",
    "resolve_agent_delegation",
]
