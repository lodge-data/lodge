"""
Build agent context (tools + data source descriptions) dynamically
based on what a project actually has connected.
"""

import uuid

from sqlalchemy import func
from sqlmodel import col, select

from backend.core.agent.access_change_tool import AccessChangeTool
from backend.core.agent.agent_project_assets import load_agent_project_assets
from backend.core.agent.artifact_materialization_tool import MaterializeArtifactTool
from backend.core.agent.ask_user_tool import AskUserTool
from backend.core.agent.asset_avatar_tool import (
    InspectWebImageTool,
    ListAssetAvatarsTool,
    SetAssetAvatarTool,
)
from backend.core.agent.asset_lifecycle_tool import ManageProjectAssetsTool
from backend.core.agent.authorized_tools import AuthorizedTool, agent_principal
from backend.core.agent.context_manifest import build_agent_context as build_agent_context
from backend.core.agent.context_visibility import table_metadata
from backend.core.agent.corpus_profile_tool import CorpusProfileTool
from backend.core.agent.delegation import delegated_agent_tool_names
from backend.core.agent.document_citation_tool import VerifyDocumentQuoteTool
from backend.core.agent.document_search_tools import (
    GetChunkContextTool,
    ListDocumentsTool,
    SearchDocumentsTool,
)
from backend.core.agent.document_workspace.search_tools import (
    SearchDocumentWorkspacesTool,
)
from backend.core.agent.firecrawl_search_tool import FirecrawlSearchTool
from backend.core.agent.firecrawl_tool import (
    FirecrawlExtractTool,
    FirecrawlMapTool,
    FirecrawlScrapeTool,
    firecrawl_agent_tools_enabled,
)
from backend.core.agent.goal_tools import (
    CreateGoalTool,
    GetGoalTool,
    UpdateGoalTool,
    UpdatePlanTool,
)
from backend.core.agent.lineage_trace_tool import TraceLineageTool
from backend.core.agent.ontology_tools import register_ontology_tools
from backend.core.agent.project_branch_tool import ProjectBranchTool
from backend.core.agent.project_overview_tool import ProjectOverviewTool
from backend.core.agent.project_sql_catalog import agent_usable_tables
from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool
from backend.core.agent.publication.control_tool import PublicationControlTool
from backend.core.agent.publication.tool import QueryPublicationsTool
from backend.core.agent.registry import ToolRegistry
from backend.core.agent.run_python.tool import RunPythonTool
from backend.core.agent.search_tool import SearchProjectAssetsTool
from backend.core.agent.skills.tool import LoadSkillTool
from backend.core.agent.supervised_reads.process_host import warm_up as warm_up_readers
from backend.core.agent.wait_tools import AwaitBackgroundWorkTool
from backend.core.agent.web_search_tool import WebSearchTool, tenant_exa_api_key
from backend.core.agent.workspace_build.tool import BuildWorkspaceAssetTool
from backend.core.agent.workspace_tabs.tools import (
    CloseWorkspaceTabTool,
    OpenWorkspaceTabTool,
    ReadWorkspaceStateTool,
    SwitchActiveWorkspaceTool,
)
from backend.core.auth.base import AuthUser
from backend.core.authz.resolver import resolve_project_authz
from backend.core.connectors.service_state import in_service_clause
from backend.core.embeddings.base import EmbeddingProvider
from backend.core.registry import ToolContext, all_workspace_modules
from backend.core.vectors.base import VectorStore

# Non-control tools that materialize assets and must satisfy the lineage contract.
ARTIFACT_PRODUCING_AGENT_TOOLS: frozenset[str] = frozenset({"run_python", "materialize_artifact"})


def build_tool_registry(
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    conversation_id: uuid.UUID,
    embedder: EmbeddingProvider | None,
    vectors: VectorStore | None,
    session_factory,
    active_workspace_id: str | None = None,
    active_workspace_kind: str | None = None,
    auth_user: AuthUser | None = None,
    model_admission=None,
) -> tuple[ToolRegistry, list[dict]]:
    """Build identity-bound project tools and prompt data descriptions."""
    from backend.models.connectors.configs import ConnectorConfig
    from backend.models.documents.documents import Document
    from backend.models.documents.workspaces import DocumentWorkspace
    from backend.models.projects.projects import get_project_tenant_id
    from backend.models.tables.data_tables import DataTable

    with session_factory() as session:
        auth_user = agent_principal(session, user_id, auth_user)
        authz = resolve_project_authz(session, project_id, auth_user)
        caller_caps = authz.capabilities if authz is not None else frozenset()
    registry = ToolRegistry(
        visible=lambda tool: (
            "agent.use" in caller_caps
            and tool.name() in delegated_agent_tool_names([tool], caller_caps)
        ),
        authorize=lambda tool: AuthorizedTool(
            tool,
            session_factory=session_factory,
            project_id=project_id,
            caller=auth_user,
            model_admission=model_admission,
            conversation_id=conversation_id,
        ),
    )
    data_sources: list[dict] = []
    registry.register_core(GetGoalTool(session_factory, conversation_id))
    registry.register_core(CreateGoalTool(session_factory, conversation_id))
    registry.register_core(UpdateGoalTool(session_factory, conversation_id))
    registry.register_core(UpdatePlanTool(session_factory, conversation_id))
    registry.register_core(
        AwaitBackgroundWorkTool(
            session_factory,
            conversation_id,
            project_id=project_id,
            user_id=user_id,
            auth_user=auth_user,
        )
    )
    registry.register_core(
        AskUserTool(
            session_factory,
            project_id=project_id,
            user_id=user_id,
            conversation_id=conversation_id,
            auth_user=auth_user,
        )
    )
    registry.register_core(AccessChangeTool(project_id=project_id, auth_user=auth_user))
    registry.register_core(LoadSkillTool(conversation_id))
    registry.register_core(
        ProjectBranchTool(
            session_factory,
            project_id,
            user_id,
            auth_user=auth_user,
            conversation_id=conversation_id,
        )
    )
    registry.register_core(
        ManageProjectAssetsTool(
            session_factory,
            project_id=project_id,
            user_id=user_id,
            auth_user=auth_user,
        )
    )

    registry.register_query(
        BuildWorkspaceAssetTool(
            session_factory=session_factory,
            conversation_id=conversation_id,
            project_id=project_id,
            user_id=user_id,
            auth_user=auth_user,
            active_workspace_id=active_workspace_id,
            active_workspace_kind=active_workspace_kind,
        )
    )
    registry.register_query(
        MaterializeArtifactTool(
            session_factory=session_factory,
            conversation_id=conversation_id,
            project_id=project_id,
            user_id=user_id,
            auth_user=auth_user,
        )
    )

    # Tab tools re-check the workspace boundary when given an existing id.
    registry.register_core(
        OpenWorkspaceTabTool(
            session_factory,
            conversation_id,
            user_id,
            project_id,
            auth_user=auth_user,
        )
    )
    registry.register_core(CloseWorkspaceTabTool(session_factory, conversation_id, auth_user))
    registry.register_core(SwitchActiveWorkspaceTool(session_factory, conversation_id, auth_user))
    registry.register_core(ReadWorkspaceStateTool(session_factory, conversation_id, auth_user))
    registry.register_core(QueryPublicationsTool(session_factory, project_id, user_id=user_id))
    if auth_user is not None:
        registry.register_query(
            PublicationControlTool(
                session_factory,
                project_id,
                user_id=user_id,
                auth_user=auth_user,
                conversation_id=conversation_id,
            )
        )

    with session_factory() as session:
        document_count = session.exec(
            select(func.count())
            .select_from(Document)
            .where(Document.project_id == project_id)
            .where(col(Document.deleted_at).is_(None))
        ).one()
        searchable_doc_count = session.exec(
            select(func.count())
            .select_from(Document)
            .where(
                Document.project_id == project_id,
                Document.processing_status == "complete",
                col(Document.deleted_at).is_(None),
            )
        ).one()

        connectors = session.exec(
            select(ConnectorConfig).where(
                ConnectorConfig.project_id == project_id,
                in_service_clause(),
            )
        ).all()

        project_tenant_id = get_project_tenant_id(session, project_id)

        document_workspace_count = session.exec(
            select(func.count())
            .select_from(DocumentWorkspace)
            .where(DocumentWorkspace.project_id == project_id)
            .where(col(DocumentWorkspace.archived_at).is_(None))
            .where(func.length(func.trim(DocumentWorkspace.materialized_text)) > 0)
        ).one()

    # Without an embedder, retrieval degrades to lexical and graph expansion.
    registry.register_core(
        SearchProjectAssetsTool(
            session_factory,
            project_id,
            user_id,
            tenant_id=project_tenant_id,
            conversation_id=conversation_id,
            embedder=embedder,
            vectors=vectors,
            auth_user=auth_user,
        )
    )
    # Ground-truth corpus statistics — registered unconditionally so the
    # agent can always check what the project holds instead of
    # characterizing the data from memory.
    registry.register_core(CorpusProfileTool(session_factory, project_id))
    registry.register_core(ProjectOverviewTool(session_factory, project_id, auth_user=auth_user))
    if document_count > 0:
        registry.register_core(ListDocumentsTool(session_factory, project_id))
        registry.register_core(
            VerifyDocumentQuoteTool(
                session_factory, project_id, user_id=user_id, auth_user=auth_user
            )
        )
    if searchable_doc_count > 0 and embedder is not None and vectors is not None:
        registry.register_core(
            SearchDocumentsTool(
                embedder,
                vectors,
                project_id,
                tenant_id=project_tenant_id,
                conversation_id=conversation_id,
            )
        )
        registry.register_core(
            GetChunkContextTool(session_factory, project_id, conversation_id=conversation_id)
        )
    if document_workspace_count > 0 and embedder is not None and vectors is not None:
        registry.register_core(
            SearchDocumentWorkspacesTool(
                embedder,
                vectors,
                project_id,
                tenant_id=project_tenant_id,
            )
        )

    registry.register_query(
        TraceLineageTool(
            session_factory,
            project_id,
            user_id,
            auth_user=auth_user,
        )
    )

    registry.register_core(InspectWebImageTool())
    registry.register_core(
        ListAssetAvatarsTool(
            session_factory,
            project_id,
            tenant_id=project_tenant_id,
        )
    )
    registry.register_core(
        SetAssetAvatarTool(
            session_factory,
            project_id,
            user_id,
            tenant_id=project_tenant_id,
        )
    )

    entity_count = register_ontology_tools(
        registry,
        session_factory=session_factory,
        project_id=project_id,
        user_id=user_id,
        auth_user=auth_user,
    )
    if entity_count > 0:
        data_sources.append(
            {
                "type": "ontology",
                "name": "Knowledge graph with network analysis",
                "doc_count": entity_count,
            }
        )

    # The web tools read the organization's own provider credentials. Reddit
    # refuses anonymous JSON/API reads from cloud IPs, so its thread reader uses
    # a tenant's Reddit app when one is stored, else the thread's feed.
    from backend.core.agent.reddit_thread_tool import RedditThreadTool, reddit_credentials

    with session_factory() as session:
        exa_api_key = tenant_exa_api_key(session, project_tenant_id)
        reddit_app = reddit_credentials(session, project_tenant_id)

    # Public-web and news discovery is always available through the no-key
    # free default. An organization that stores its own Exa key searches Exa
    # first, at its own cost. The agent discovers candidates here, then hands
    # selected URLs to Firecrawl.
    registry.register_query(WebSearchTool(exa_api_key))
    data_sources.append(
        {
            "type": "web",
            "name": "Live public-web and news discovery",
            "doc_count": 0,
        }
    )

    # Reading a page is not gated on a crawler: most public pages are plain HTML
    # Lodge fetches itself. Without this an install with no Firecrawl could find
    # pages but never open one.
    registry.register_query(FirecrawlScrapeTool())

    # Web crawling via Firecrawl. Not gated on existing data: the point is to
    # retrieve NEW records from discovered or already-known URLs, so it must be
    # available even when the ontology is empty. Gated only on Firecrawl being
    # configured, so a dead tool is never advertised.
    if firecrawl_agent_tools_enabled():
        registry.register_query(FirecrawlSearchTool())
        registry.register_query(FirecrawlMapTool())
        registry.register_query(FirecrawlExtractTool())
        data_sources.append(
            {
                "type": "web",
                "name": "Live web search, crawl, and structured extraction (Firecrawl)",
                "doc_count": 0,
            }
        )

    # Without an app the tool reads the thread's public feed.
    registry.register_query(RedditThreadTool(reddit_app))
    data_sources.append({"type": "web", "name": "Reddit posts and threads", "doc_count": 0})

    with session_factory() as session:
        tables = session.exec(
            select(DataTable).where(
                DataTable.project_id == project_id,
                DataTable.status == "active",
            )
        ).all()
        # Table names, columns and row counts reach the model through tool
        # descriptions, so only tables admitted for the agent are described.
        agent_tables = (
            agent_usable_tables(session, project_id, auth_user, tables)
            if tables and {"asset.read.metadata", "asset.read.content"} <= caller_caps
            else []
        )

    tables_meta: list[dict] = table_metadata(agent_tables)
    project_sql_tool: QueryProjectSqlTool | None = None
    if tables or entity_count > 0:
        project_sql_tool = QueryProjectSqlTool(
            session_factory,
            project_id,
            tables_meta,
            user_id=user_id,
            auth_user=auth_user,
        )
        registry.register_query(project_sql_tool)
        # Loading takes seconds, so start before the model asks its first question.
        warm_up_readers()

    if agent_tables:
        data_sources.append(
            {
                "type": "tables",
                "name": f"{len(agent_tables)} data table(s)",
                "doc_count": sum(t.row_count or 0 for t in agent_tables),
            }
        )

    # The agent's code-interpreter surface: sandboxed Python over staged
    # conversation files with governed File-asset delivery.
    registry.register_query(
        RunPythonTool(
            session_factory=session_factory,
            conversation_id=conversation_id,
            project_id=project_id,
            user_id=user_id,
            auth_user=auth_user,
            table_query=project_sql_tool,
        )
    )

    with session_factory() as session:
        context_assets = load_agent_project_assets(
            session,
            project_id=project_id,
            tenant_id=project_tenant_id,
            conversation_id=conversation_id,
        )
    if context_assets:
        data_sources.append(
            {
                "type": "conversation_assets",
                "name": "Chat attachments: "
                + ", ".join(asset["display_name"] for asset in context_assets[:5]),
                "doc_count": len(context_assets),
                "assets": context_assets,
            }
        )

    tool_ctx = ToolContext(
        project_id=project_id,
        user_id=user_id,
        conversation_id=conversation_id,
        session_factory=session_factory,
        auth_user=auth_user,
        active_workspace_id=active_workspace_id,
        active_workspace_kind=active_workspace_kind,
        entity_count=entity_count,
        tables_meta=tuple(tables_meta),
    )

    for module in all_workspace_modules():
        if module.query_tool_factory is not None:
            tool = module.query_tool_factory(tool_ctx)
            if tool is not None:
                registry.register_query(tool)
        for factory in module.control_tool_factories:
            tool = factory(tool_ctx)
            if tool is not None:
                registry.register_control(module.workspace_type, tool)

    if connectors:
        source_names = [c.display_name or c.connector_type for c in connectors]
        data_sources.append(
            {
                "type": "combined",
                "name": ", ".join(source_names),
                "doc_count": document_count,
            }
        )
    elif document_count > 0:
        data_sources.append(
            {
                "type": "upload",
                "name": "Uploaded files",
                "doc_count": document_count,
            }
        )

    return registry, data_sources
