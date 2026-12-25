"""A partially cleared member's project chat answers from the rows they may read.

Mirrors a tenant project where each rep holds keys for their own accounts and
reads governed entity types through the research chat: the shell is withheld,
``query_ontology`` is loaded through ``tool_search``, and the model's calls
arrive the way strict tool calling sends them, with every optional field
present and unused strings "".
"""

from __future__ import annotations

import asyncio
import uuid
from typing import Any

import pytest
from sqlmodel import Session

from backend.core.agent.context import build_agent_context
from backend.core.agent.contracts import Tool
from backend.core.agent.tool_discovery import DeferredTool, initially_visible_tools
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.sandbox import os_launch
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.ontology.property_values.service import (
    sync_property_values_for_entity_ids,
)
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
)
from backend.tests.support.guest_access import (
    owner_role as seed_owner_role,
)

pytestmark = pytest.mark.unit

_REP_CAPABILITIES = [
    "project.read",
    "project.member.read",
    "asset.read.metadata",
    "ontology.schema.read",
    "ontology.workspace.read",
    "ontology.data.read",
    "ontology.data.write",
    "operation.type.read",
    "operation.run.read",
    "operation.run.propose",
    "operation.run.execute",
    "app.read",
    "agent.use",
    "agent.tool.read",
    "model.read",
    "asset.write.content",
]
_REP_TYPES = ("account", "program_commitment")
_VALUES = ("E-120", "E-121", "E-122", "WH-SP")


def _strict_call(**overrides: Any) -> dict[str, Any]:
    """A query_ontology call shaped like a strict tool call: every field sent."""

    return {
        "entity_type": "",
        "name_query": "",
        "limit": 50,
        "offset": 0,
        "include_relationships": True,
        "as_of": "",
        "relationship_limit": 10,
        "include_timeseries": False,
        "timeseries_property": "",
        "timeseries_start": "",
        "timeseries_end": "",
        "timeseries_granularity": "raw",
        "include_operations": False,
        "property_filters": [],
        "list_filterable_properties": False,
        **overrides,
    }


@pytest.fixture(autouse=True)
def _available_shell_sandbox(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os_launch, "resolve_isolation_mode", lambda: None)


@pytest.fixture
def scenario(db_session: Session, provisioned_tenant, admin_user: User) -> dict[str, Any]:
    tenant_id = provisioned_tenant.id

    def user(name: str) -> User:
        row = User(
            tenant_id=tenant_id,
            email=f"{name}-{uuid.uuid4().hex[:8]}@example.test",
            display_name=name,
            hashed_password="x",
            is_active=True,
        )
        db_session.add(row)
        db_session.flush()
        return row

    entity_ids: list[uuid.UUID] = []
    owner = user("owner")
    project = Project(tenant_id=tenant_id, name="Distributor", owner_id=owner.id)
    db_session.add(project)
    db_session.flush()
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=tenant_id, project_id=project.id, name="rep_id", value_type="string"
        )
    )

    def role(name: str, capabilities: list[str]) -> RoleDefinition:
        row = RoleDefinition(
            tenant_id=tenant_id,
            project_id=project.id,
            scope="project",
            key=f"{name.lower().replace(' ', '-')}-{uuid.uuid4().hex[:6]}",
            name=name,
            capabilities=capabilities,
            public_label="member",
            grants_project_read=True,
            created_by=admin_user.id,
        )
        db_session.add(row)
        db_session.flush()
        return row

    rep_role = role("Sales rep", _REP_CAPABILITIES)
    manager_role = role("Sales manager", _REP_CAPABILITIES)
    owner_role = role("Owner", _REP_CAPABILITIES)
    reps = define_dimension(db_session, project, "rep", [*_VALUES, "OWNER"])

    def member(name: str, member_role: RoleDefinition, values: tuple[str, ...]) -> User:
        row = user(name)
        db_session.add(
            ProjectMember(
                tenant_id=tenant_id,
                project_id=project.id,
                user_id=row.id,
                role_id=member_role.id,
                added_by=admin_user.id,
            )
        )
        db_session.flush()
        if values:
            grant_principal(db_session, reps, AccessPrincipal("user", str(row.id)), *values)
        return row

    maria = member("Maria", rep_role, ("E-121",))
    dana = member("Dana", manager_role, _VALUES)
    walt = member("Walt", owner_role, (*_VALUES, "OWNER"))

    # Every row carries its rep's key; "economics" rows carry an owner-only key.
    for entity_type in (*_REP_TYPES, "economics"):
        values = ("OWNER",) if entity_type == "economics" else _VALUES
        for value in values:
            name = (
                "Kowalski's Market"
                if (entity_type, value) == ("account", "E-121")
                else f"{entity_type} {value}"
            )
            entity = Entity(
                tenant_id=tenant_id,
                project_id=project.id,
                entity_type=entity_type,
                canonical_name=name,
                properties={"rep_id": value},
            )
            db_session.add(entity)
            db_session.flush()
            entity_ids.append(entity.id)
            restrict_entity(db_session, reps, entity.id, value)
    with seed_owner_role(db_session):
        sync_property_values_for_entity_ids(
            db_session, tenant_id=tenant_id, project_id=project.id, entity_ids=entity_ids
        )
    db_session.commit()
    return {"project": project, "maria": maria, "dana": dana, "walt": walt}


def _chat_query_tool(session_factory, project: Project, user: User) -> Tool:
    """Build the chat's tools as the stream does and load query_ontology."""

    with tenant_scope(project.tenant_id):
        tools, _ = build_agent_context(
            project_id=project.id,
            user_id=user.id,
            conversation_id=uuid.uuid4(),
            embedder=None,
            vectors=None,
            session_factory=session_factory,
            auth_user=AuthUser(
                user_id=str(user.id),
                email=user.email,
                display_name=user.display_name,
                tenant_id=user.tenant_id,
            ),
        )
    visible = {tool.name(): tool for tool in initially_visible_tools(tools)}
    if "tool_search" in visible:
        loaded = asyncio.run(visible["tool_search"].execute({"query": "records M-360 stores"}))
        assert "query_ontology" in loaded["loaded_tool_names"]
    deferred = {tool.name(): tool for tool in tools if isinstance(tool, DeferredTool)}
    return deferred.get("query_ontology") or visible["query_ontology"]


def _run(tool: Tool, project: Project, user: User, **overrides: Any) -> dict[str, Any]:
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(user.id))):
        return asyncio.run(tool.execute(_strict_call(**overrides)))


def _names(result: dict[str, Any]) -> set[str]:
    return {row["name"] for row in result["entities"]}


def _types(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {row["entity_type"]: row["count"] for row in rows}


def test_rep_chat_reads_only_their_rows_with_strict_tool_calls(
    db_session: Session, session_factory, scenario: dict[str, Any]
) -> None:
    project = scenario["project"]
    user = scenario["maria"]
    query = _chat_query_tool(session_factory, project, user)

    assert _names(_run(query, project, user)) == {
        "Kowalski's Market",
        "program_commitment E-121",
    }
    assert _names(_run(query, project, user, entity_type="program_commitment")) == {
        "program_commitment E-121"
    }
    assert _names(_run(query, project, user, name_query="Kowalski")) == {"Kowalski's Market"}
    assert _names(
        _run(
            query,
            project,
            user,
            entity_type="program_commitment",
            property_filters=["rep_id:eq:E-121"],
        )
    ) == {"program_commitment E-121"}
    assert _run(query, project, user, entity_type="economics")["entities"] == []

    guessed = _run(query, project, user, entity_type="store")
    assert guessed["entities"] == []
    assert _types(guessed["available_entity_types"]) == {"account": 1, "program_commitment": 1}

    listing = _run(query, project, user, list_filterable_properties=True)
    assert _types(listing["entity_types"]) == {"account": 1, "program_commitment": 1}


def test_manager_chat_reads_the_union_of_their_bindings(
    db_session: Session, session_factory, scenario: dict[str, Any]
) -> None:
    project = scenario["project"]
    user = scenario["dana"]
    query = _chat_query_tool(session_factory, project, user)

    assert _names(_run(query, project, user, entity_type="program_commitment")) == {
        f"program_commitment {value}" for value in _VALUES
    }
    assert _run(query, project, user, entity_type="economics")["entities"] == []
    assert _types(_run(query, project, user, entity_type="store")["available_entity_types"]) == {
        "account": 4,
        "program_commitment": 4,
    }


def test_fully_cleared_member_chat_reads_every_type(
    db_session: Session, session_factory, scenario: dict[str, Any]
) -> None:
    project = scenario["project"]
    user = scenario["walt"]
    query = _chat_query_tool(session_factory, project, user)

    assert _names(_run(query, project, user, entity_type="economics")) == {"economics OWNER"}
    assert len(_run(query, project, user)["entities"]) == 9
    assert _types(_run(query, project, user, list_filterable_properties=True)["entity_types"]) == {
        "account": 4,
        "program_commitment": 4,
        "economics": 1,
    }
