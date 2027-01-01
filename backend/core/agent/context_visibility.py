"""Filter tool discovery and prompt metadata before either reaches the model."""

from backend.core.agent.authorized_tools import agent_principal
from backend.core.authz.resolver import resolve_project_authz
from backend.modules.permissions.unrestricted_reads import unrestricted_project_read

_SOURCE_DOMAINS = {
    "ontology": frozenset({"ontology.data.read"}),
    "tables": frozenset({"asset.read.content"}),
    "conversation_assets": frozenset({"asset.read.content"}),
    "combined": frozenset({"asset.read.content", "connector.read"}),
    "upload": frozenset({"asset.read.content"}),
    "web": frozenset({"agent.web.use"}),
}


def visible_agent_context(session_factory, project_id, user_id, auth_user, registry, sources):
    with session_factory() as session:
        caller = agent_principal(session, user_id, auth_user)
        authz = resolve_project_authz(session, project_id, caller)
        if authz is None or "agent.use" not in authz.capabilities:
            return caller, frozenset(), []
        from backend.core.agent.delegation import delegated_agent_tool_names

        allowed = delegated_agent_tool_names(registry.all_tools, authz.capabilities)
        # Counts, connector names and attachment metadata are corpus reads too.
        unrestricted = unrestricted_project_read(
            session,
            project_id=project_id,
            caller=caller,
            authz=authz,
            private_items_hidden=True,
        )
        visible = [
            source
            for source in sources
            if source["type"] in _SOURCE_DOMAINS
            and _SOURCE_DOMAINS[source["type"]] <= authz.capabilities
            and (source["type"] == "web" or unrestricted)
        ]
        return caller, allowed, visible


def table_metadata(tables):
    return [
        {
            "id": str(t.id),
            "pg_table_name": t.pg_table_name,
            "display_name": t.display_name,
            "columns": t.columns or [],
            "row_count": t.row_count or 0,
        }
        for t in tables
    ]
