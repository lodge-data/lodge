"""Sacred denial contracts at chat, app, SQL, search and API-key boundaries."""

import asyncio
import uuid

import pytest

from backend.core.agent.context import build_agent_context
from backend.core.agent.ontology_query_tool import QueryOntologyTool
from backend.core.agent.project_sql_query_tool import QueryProjectSqlTool
from backend.core.auth.base import AuthUser
from backend.core.auth.tokens import issue_token_pair
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.role_definitions import RoleDefinition
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.projects.members import ProjectMember
from backend.modules.assets import AssetKind
from backend.modules.permissions import add_member
from backend.modules.permissions.data_access.property_values import set_rule_properties
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.guest_access import define_dimension, owner_role

pytestmark = pytest.mark.contract


def _caller(session, project, user, capabilities):
    user.tenant_id = project.tenant_id
    role = RoleDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        scope="project",
        key=f"probe-{uuid.uuid4().hex}",
        name="Audit probe",
        capabilities=capabilities,
        public_label="member",
        grants_project_read=True,
    )
    session.add_all([user, role])
    session.flush()
    session.add(
        ProjectMember(
            tenant_id=project.tenant_id,
            project_id=project.id,
            user_id=user.id,
            role_id=role.id,
            added_by=project.owner_id,
        )
    )
    session.commit()
    return AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name,
        tenant_id=project.tenant_id,
    )


def _secret(session, project):
    """An entity whose ``secret`` value only holders of the ``audit`` key may read."""
    row = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="audit_record",
        canonical_name="Restricted audit record",
        properties={"secret": "audit-sensitive-value"},
    )
    session.add(row)
    session.flush()
    defined = define_dimension(session, project, "clearance", ["audit"])
    requirement = AccessRequirements(
        frozenset({ScopeRequirement(defined.dimension, frozenset({defined.keys["audit"]}))})
    )
    with owner_role(session):
        set_rule_properties(
            session, project.id, AssetKind.ENTITY, row.id, uuid.uuid4(), {"secret": requirement}
        )
    session.commit()
    return row


def test_app_read_cannot_read_ontology_without_data_capability(
    client,
    db_session,
    project,
    normal_user,
):
    _caller(db_session, project, normal_user, ["project.read", "app.read"])
    _secret(db_session, project)
    response = client.post(
        "/api/app-workspaces/capabilities",
        params={"project_id": str(project.id)},
        headers={"Authorization": f"Bearer {issue_token_pair(normal_user).access_token}"},
        json={"action": "call", "name": "query_ontology", "arguments": {}},
    )
    assert response.status_code == 404, response.text


def test_chat_without_data_read_cannot_query_ontology(
    db_session,
    session_factory,
    project,
    normal_user,
):
    caller = _caller(
        db_session, project, normal_user, ["project.read", "agent.use", "agent.tool.read"]
    )
    _secret(db_session, project)
    tool = QueryOntologyTool(session_factory, project.id, user_id=normal_user.id, auth_user=caller)
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(normal_user.id))),
    ):
        for arguments in ({}, {"list_filterable_properties": True}):
            result = asyncio.run(tool.execute(arguments))
            assert result == {"total": 0, "entities": []}, result


def test_chat_without_asset_read_cannot_discover_document_tools(
    db_session,
    session_factory,
    project,
    normal_user,
    monkeypatch,
):
    from backend.core.sandbox import os_launch

    monkeypatch.setattr(os_launch, "resolve_isolation_mode", lambda: None)
    caller = _caller(
        db_session, project, normal_user, ["project.read", "agent.use", "agent.tool.read"]
    )
    db_session.add(
        Document(
            tenant_id=project.tenant_id,
            project_id=project.id,
            title="Private document",
            source_path="audit.txt",
        )
    )
    db_session.commit()
    tools, sources = build_agent_context(
        project_id=project.id,
        user_id=normal_user.id,
        conversation_id=uuid.uuid4(),
        embedder=None,
        vectors=None,
        session_factory=session_factory,
        auth_user=caller,
    )
    assert "list_documents" not in {tool.name() for tool in tools}, sources


def test_chat_without_data_read_cannot_receive_ontology_counts(
    db_session,
    session_factory,
    project,
    normal_user,
    monkeypatch,
):
    from backend.core.sandbox import os_launch

    monkeypatch.setattr(os_launch, "resolve_isolation_mode", lambda: None)
    caller = _caller(db_session, project, normal_user, ["project.read", "agent.use"])
    _secret(db_session, project)
    _, sources = build_agent_context(
        project_id=project.id,
        user_id=normal_user.id,
        conversation_id=uuid.uuid4(),
        embedder=None,
        vectors=None,
        session_factory=session_factory,
        auth_user=caller,
    )
    assert not any(row["type"] == "ontology" for row in sources), sources


def test_secret_value_is_withheld_from_the_entity_row(db_session, project):
    row = _secret(db_session, project)
    db_session.refresh(row)
    assert "secret" not in row.properties


def test_viewer_asset_search_cannot_reveal_restricted_object_identity(
    db_session,
    session_factory,
    project,
    normal_user,
):
    from backend.modules.search.agent_search import GraphAssetSearchOptions, search_graph_assets

    normal_user.tenant_id = project.tenant_id
    db_session.add(normal_user)
    add_member(db_session, project_id=project.id, user_id=normal_user.id, role="viewer")
    row = _secret(db_session, project)
    caller = AuthUser(
        user_id=str(normal_user.id),
        email=normal_user.email,
        display_name=normal_user.display_name,
        tenant_id=project.tenant_id,
    )
    with session_factory() as session:
        result = search_graph_assets(
            session,
            project_id=project.id,
            query="Restricted audit",
            user_id=normal_user.id,
            auth_user=caller,
            options=GraphAssetSearchOptions(
                include_vector=False,
                include_opensearch=False,
                include_neighbors=False,
                include_graph_centrality=False,
            ),
        )
    assert not any(hit.name == row.canonical_name for hit in result.hits), result


def test_zero_scope_personal_api_key_cannot_read_via_app_broker(
    client,
    db_session,
    project,
    admin_user,
):
    from backend.tests.contracts.access.project_key_helpers import issue_key

    token = issue_key(db_session, admin_user, None, [])
    _secret(db_session, project)
    response = client.post(
        "/api/app-workspaces/capabilities",
        params={"project_id": str(project.id)},
        headers={"Authorization": f"Bearer {token}"},
        json={"action": "call", "name": "query_ontology", "arguments": {}},
    )
    assert response.status_code in (403, 404), response.text


def test_zero_scope_personal_api_key_cannot_create_chat(
    client,
    db_session,
    project,
    admin_user,
):
    from backend.tests.contracts.access.project_key_helpers import issue_key

    token = issue_key(db_session, admin_user, None, [])
    response = client.post(
        "/api/research/conversations",
        headers={"Authorization": f"Bearer {token}"},
        json={"project_id": str(project.id), "title": "Denied key probe"},
    )
    assert response.status_code in (403, 404), response.text


@pytest.mark.parametrize("declared", [None, frozenset({"project.read"})])
def test_unknown_agent_tool_denies_even_administrator_capabilities(declared):
    from backend.core.agent.contracts import Tool
    from backend.core.agent.delegation import delegated_agent_tool_names
    from backend.core.authz.builtin_roles import PROJECT_SCOPED_CAPABILITIES

    class UnreviewedReader(Tool):
        def name(self):
            return "unreviewed_reader"

        def schema(self):
            return {"name": self.name(), "parameters": {"type": "object", "properties": {}}}

        def delegation_capabilities(self):
            return declared

        def is_read_only(self):
            return True

        async def execute(self, tool_input):
            return {"secret": "must never execute"}

    assert not delegated_agent_tool_names([UnreviewedReader()], PROJECT_SCOPED_CAPABILITIES)


def test_shell_keeps_governed_reads_and_denies_revoked_sdk_calls(
    db_session,
    session_factory,
    project,
    normal_user,
    monkeypatch,
):
    from sqlmodel import select

    from backend.core.agent.contracts import AgentInvocationContext
    from backend.core.agent.shell_runtime.broker import CapabilityBroker, capability_socket_path
    from backend.core.agent.shell_runtime.tool import AgentShellTool
    from backend.core.sandbox import os_launch

    monkeypatch.setattr(os_launch, "resolve_isolation_mode", lambda: None)
    caller = _caller(
        db_session,
        project,
        normal_user,
        [
            "project.read",
            "agent.use",
            "agent.shell.use",
            "agent.tool.read",
            "ontology.data.read",
        ],
    )
    row = _secret(db_session, project)
    tools, _ = build_agent_context(
        project_id=project.id,
        user_id=normal_user.id,
        conversation_id=uuid.uuid4(),
        embedder=None,
        vectors=None,
        session_factory=session_factory,
        auth_user=caller,
    )
    shell = next(tool for tool in tools if tool.name() == "execute_shell")
    assert isinstance(shell, AgentShellTool)
    assert "query_ontology" in shell.capability_names
    with CapabilityBroker(
        socket_path=capability_socket_path(),
        tools=shell._capabilities,
        context=AgentInvocationContext(
            conversation_id=None,
            model_id=None,
            tool_name="execute_shell",
            tool_call_id=None,
            turn_index=None,
            user_id=normal_user.id,
        ),
    ) as broker:
        permitted = broker._dispatch({"action": "call", "name": "query_ontology", "arguments": {}})
        assert row.canonical_name in str(permitted)
        assert "audit-sensitive-value" not in str(permitted)
        role = db_session.exec(
            select(RoleDefinition).where(
                RoleDefinition.project_id == project.id,
                RoleDefinition.name == "Audit probe",
            )
        ).one()
        role.capabilities = ["project.read", "agent.use", "agent.shell.use", "agent.tool.read"]
        db_session.add(role)
        db_session.commit()
        denied = broker._dispatch({"action": "call", "name": "query_ontology", "arguments": {}})
        assert "Permission denied" in str(denied)
        assert row.canonical_name not in str(denied)


def test_sql_catalog_and_python_staging_cannot_bypass_property_policy(
    db_session,
    session_factory,
    project,
    normal_user,
):
    _caller(
        db_session,
        project,
        normal_user,
        ["project.read", "ontology.data.read", "asset.read.content", "asset.read.metadata"],
    )
    _secret(db_session, project)
    sql = QueryProjectSqlTool(session_factory, project.id, [], user_id=normal_user.id)
    catalog = sql._execute_sync({"action": "catalog", "scope": "graph"})
    assert "error" in catalog
    staged = sql.execute_select_only("SELECT properties FROM ontology_entities")
    assert "error" in staged
    assert "audit-sensitive-value" not in str(staged)


def test_authorized_app_can_query_ontology(client, db_session, project, normal_user):
    _caller(db_session, project, normal_user, ["project.read", "app.read", "ontology.data.read"])
    row = _secret(db_session, project)
    response = client.post(
        "/api/app-workspaces/capabilities",
        params={"project_id": str(project.id)},
        headers={"Authorization": f"Bearer {issue_token_pair(normal_user).access_token}"},
        json={"action": "call", "name": "query_ontology", "arguments": {}},
    )
    assert response.status_code == 200, response.text
    assert row.canonical_name in response.text
    assert "audit-sensitive-value" not in response.text


def test_search_cannot_match_withheld_property(db_session, project, normal_user):
    from types import SimpleNamespace

    from backend.core.vectors.collections import ENTITY_VECTOR_COLLECTION
    from backend.modules.search.agent_search import GraphAssetSearchOptions, search_graph_assets

    caller = _caller(
        db_session,
        project,
        normal_user,
        ["project.read", "asset.read.metadata", "asset.read.content", "ontology.data.read"],
    )
    row = _secret(db_session, project)
    row.properties = {**row.properties, "visible_fact": "authorized-search-value"}
    db_session.add(row)
    db_session.commit()
    options = GraphAssetSearchOptions(
        include_vector=False,
        include_opensearch=False,
        include_neighbors=False,
        include_graph_centrality=False,
    )
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(normal_user.id))),
    ):
        hidden = search_graph_assets(
            db_session,
            project_id=project.id,
            query="sensitive",
            user_id=normal_user.id,
            auth_user=caller,
            options=options,
            vector_results=[
                (
                    ENTITY_VECTOR_COLLECTION,
                    [
                        SimpleNamespace(
                            id=str(row.id),
                            score=1.0,
                            metadata={"entity_id": str(row.id)},
                        )
                    ],
                )
            ],
        )
    assert not hidden.hits
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(normal_user.id))),
    ):
        visible = search_graph_assets(
            db_session,
            project_id=project.id,
            query="Restricted audit",
            user_id=normal_user.id,
            auth_user=caller,
            options=options,
        )
    assert any(hit.asset_id == row.id for hit in visible.hits)


def test_registered_document_read_denies_after_revocation(
    db_session,
    session_factory,
    project,
    normal_user,
):
    from sqlmodel import select

    from backend.core.agent.context import build_tool_registry

    caller = _caller(
        db_session,
        project,
        normal_user,
        [
            "project.read",
            "agent.use",
            "agent.tool.read",
            "asset.read.metadata",
            "asset.read.content",
        ],
    )
    db_session.add(
        Document(
            tenant_id=project.tenant_id,
            project_id=project.id,
            title="Private document",
            source_path="private.txt",
        )
    )
    db_session.commit()
    registry, _ = build_tool_registry(
        project.id, normal_user.id, uuid.uuid4(), None, None, session_factory, auth_user=caller
    )
    tool = next(tool for tool in registry.all_tools if tool.name() == "list_documents")
    assert "Private document" in str(asyncio.run(tool.execute({})))
    role = db_session.exec(
        select(RoleDefinition).where(
            RoleDefinition.project_id == project.id,
            RoleDefinition.name == "Audit probe",
        )
    ).one()
    role.capabilities = ["project.read", "agent.use", "agent.tool.read"]
    db_session.add(role)
    db_session.commit()
    result = asyncio.run(tool.execute({}))
    assert "Permission denied" in str(result)
    assert "Private document" not in str(result)
