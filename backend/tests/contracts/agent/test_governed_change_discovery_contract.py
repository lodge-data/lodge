"""A naive request for a governed change reaches the project's operations.

Live failure: a project member without the agent shell asked "The Secretary
resigned and assumption A08 about leadership sponsorship no longer holds.
Propose a replacement assumption ... citing the CRS report." The project had
an approval-gated operation for exactly that on its decision records. The
agent searched tools three times, never surfaced propose_ontology_operation,
wrote the proposal as chat text, and read an uploaded modelling table as the
assumption's status. Two things made that the only path open to it:

- ``query_ontology`` read with the world-view filter, so in a project with
  any world types every operational record (the targets of operations, and
  the system of record for their own status) was invisible to the agent;
- tool search ranked tools on text that never contained the project's
  operation names or the words an operator uses ("suggest", "replace",
  "assumptions").

These cases use the operator's own phrasing, with no Lodge vocabulary.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlmodel import Session

from backend.core.agent.authorized_tools import AuthorizedTool
from backend.core.agent.context import build_agent_context
from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.ontology_operation_catalog import MAX_CATALOG_ENTRIES
from backend.core.agent.ontology_operation_control_tool import ControlOntologyOperationTool
from backend.core.agent.ontology_operation_tools import ProposeOntologyOperationTool
from backend.core.agent.ontology_query_tool import QueryOntologyTool
from backend.core.auth.base import AuthUser
from backend.core.sandbox import os_launch
from backend.models.access.role_definitions import RoleDefinition
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    STRATUM_WORLD,
    EntityTypeDefinition,
)
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import create_operation_type
from backend.tests.support.guest_access import define_dimension, restrict_entity

pytestmark = pytest.mark.unit

# The phrasings an operator uses, including the query the live agent sent.
NAIVE_PROPOSAL_QUERIES = (
    "assumptions log A08 leadership sponsorship",
    "suggest a replacement assumption",
    "this assumption no longer holds, propose a new one",
    "flag this decision for review",
    "submit a change request for my manager to sign off",
)
NAIVE_REVIEW_QUERIES = (
    "approve the pending change",
    "what proposals are waiting for review",
)


@pytest.fixture(autouse=True)
def _available_shell_sandbox(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(os_launch, "resolve_isolation_mode", lambda: None)


def _seed_mixed_project(db_session: Session, project: Project, admin_user: User) -> Entity:
    """A world type plus operational decision/assumption records with operations."""

    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="organization",
            display_name="Organization",
            stratum=STRATUM_WORLD,
        )
    )
    for name, display_name in (("decision", "Decision"), ("assumption", "Assumption")):
        db_session.add(
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                display_name=display_name,
                stratum=STRATUM_OPERATIONAL,
                operational_config={
                    "enabled": True,
                    "initial_state": "open",
                    "states": [{"name": "open", "display_name": "Open"}],
                },
            )
        )
    db_session.commit()
    world = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Department of Example",
        properties={},
    )
    decision = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="decision",
        canonical_name="Program refresh 2026",
        properties={},
    )
    assumption = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="assumption",
        canonical_name="A08 Leadership sponsorship",
        properties={"status": "active"},
    )
    db_session.add_all([world, decision, assumption])
    db_session.commit()
    for name, display_name in (
        ("propose_assumption", "Propose assumption"),
        ("flag_decision_for_review", "Flag decision for review"),
    ):
        create_operation_type(
            db_session,
            project=project,
            name=name,
            display_name=display_name,
            target_entity_type="decision",
            allowed_source_states=[],
            approval_policy={"requires_approval": True},
            execution_adapter="noop",
            actor_id=admin_user.id,
        )
    db_session.commit()
    db_session.refresh(decision)
    return decision


# The production decision-analyst role: operation authority, agent reads, and
# deliberately no blanket agent.tool.write and no shell.
ANALYST_CAPABILITIES = (
    "project.read",
    "ontology.data.read",
    "ontology.data.write",
    "agent.use",
    "agent.tool.read",
    "operation.type.read",
    "operation.run.read",
    "operation.run.propose",
    "operation.run.execute",
)
# A reviewer who lets the agent act for them: decisions need agent.tool.write.
APPROVER_CAPABILITIES = (
    "project.read",
    "ontology.data.read",
    "agent.use",
    "agent.tool.read",
    "agent.tool.write",
    "operation.type.read",
    "operation.run.read",
    "operation.run.approve",
)


def _analyst(
    db_session: Session,
    project: Project,
    normal_user: User,
    admin_user: User,
    capabilities: tuple[str, ...] = ANALYST_CAPABILITIES,
) -> AuthUser:
    """A custom project role like a decision analyst."""

    normal_user.tenant_id = project.tenant_id
    role = RoleDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        scope="project",
        key=f"analyst-{uuid.uuid4().hex[:8]}",
        name="Analyst",
        capabilities=list(capabilities),
        public_label="member",
        grants_project_read=True,
        created_by=admin_user.id,
    )
    db_session.add_all([normal_user, role])
    db_session.flush()
    db_session.add(
        ProjectMember(
            project_id=project.id,
            user_id=normal_user.id,
            role_id=role.id,
            added_by=admin_user.id,
        )
    )
    db_session.commit()
    return AuthUser(
        user_id=str(normal_user.id),
        email=normal_user.email,
        display_name=normal_user.display_name,
        tenant_id=normal_user.tenant_id,
    )


def _analyst_tools(
    session_factory: Any, project: Project, normal_user: User, caller: AuthUser
) -> dict[str, Any]:
    tools, _ = build_agent_context(
        project_id=project.id,
        user_id=normal_user.id,
        conversation_id=uuid.uuid4(),
        embedder=None,
        vectors=None,
        session_factory=session_factory,
        auth_user=caller,
    )
    return {tool.name(): tool for tool in tools}


@pytest.mark.asyncio
async def test_naive_proposal_requests_surface_the_propose_tool(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    _seed_mixed_project(db_session, project, admin_user)
    caller = _analyst(db_session, project, normal_user, admin_user)
    by_name = _analyst_tools(session_factory, project, normal_user, caller)

    assert "execute_shell" not in by_name, "fixture must exercise the tool_search path"
    search = by_name["tool_search"]
    for query in NAIVE_PROPOSAL_QUERIES:
        result = await search.execute({"query": query})
        assert "propose_ontology_operation" in result["loaded_tool_names"], query


@pytest.mark.asyncio
async def test_naive_review_requests_surface_the_decision_tool(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    _seed_mixed_project(db_session, project, admin_user)
    caller = _analyst(
        db_session, project, normal_user, admin_user, capabilities=APPROVER_CAPABILITIES
    )
    search = _analyst_tools(session_factory, project, normal_user, caller)["tool_search"]
    for query in NAIVE_REVIEW_QUERIES:
        result = await search.execute({"query": query})
        assert "control_ontology_operation" in result["loaded_tool_names"], query


def test_propose_tool_description_carries_the_project_operation_catalog(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    _seed_mixed_project(db_session, project, admin_user)
    caller = _analyst(db_session, project, normal_user, admin_user)
    description = _analyst_tools(session_factory, project, normal_user, caller)[
        "propose_ontology_operation"
    ].schema()["description"]

    assert 'propose_assumption ("Propose assumption", on decision records' in description
    assert "flag_decision_for_review" in description
    assert "needs reviewer approval" in description
    assert "Showing" not in description


def test_large_operation_catalog_is_bounded_and_labelled(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    _seed_mixed_project(db_session, project, admin_user)
    extra = MAX_CATALOG_ENTRIES + 3
    for index in range(extra):
        create_operation_type(
            db_session,
            project=project,
            name=f"record_step_{index:02d}",
            display_name=f"Record step {index:02d}",
            target_entity_type="decision",
            execution_adapter="noop",
            actor_id=admin_user.id,
        )
    db_session.commit()
    caller = _analyst(db_session, project, normal_user, admin_user)
    description = _analyst_tools(session_factory, project, normal_user, caller)[
        "propose_ontology_operation"
    ].schema()["description"]

    total = extra + 2
    assert f"Showing {MAX_CATALOG_ENTRIES} of {total}" in description
    assert description.count(" records, ") == MAX_CATALOG_ENTRIES
    assert "include_operations=true" in description


@pytest.mark.asyncio
async def test_agent_reads_operational_records_in_a_mixed_project(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    decision = _seed_mixed_project(db_session, project, admin_user)
    caller = _analyst(db_session, project, normal_user, admin_user)
    tool = AuthorizedTool(
        QueryOntologyTool(session_factory, project.id, user_id=normal_user.id, auth_user=caller),
        session_factory=session_factory,
        project_id=project.id,
        caller=caller,
    )

    assumption = await tool.execute({"name_query": "A08"})
    assert [entity["name"] for entity in assumption["entities"]] == ["A08 Leadership sponsorship"]

    target = await tool.execute({"name_query": "Program refresh", "include_operations": True})
    assert target["total"] == 1
    assert target["entities"][0]["id"] == str(decision.id)
    assert {operation["name"] for operation in target["entities"][0]["available_operations"]} == {
        "propose_assumption",
        "flag_decision_for_review",
    }

    types = await tool.execute({"list_filterable_properties": True})
    strata = {row["entity_type"]: row["stratum"] for row in types["entity_types"]}
    assert strata == {
        "organization": "world",
        "decision": "operational",
        "assumption": "operational",
    }


# Mutating tools an analyst without agent.tool.write must still not receive.
_GENERIC_WRITE_TOOLS = (
    "materialize_ontology_records",
    "correct_ontology_records",
    "attach_entity_sources",
    "manage_project_assets",
    "run_python",
)


def test_operation_authority_delegates_operation_tools_without_blanket_writes(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    _seed_mixed_project(db_session, project, admin_user)
    caller = _analyst(db_session, project, normal_user, admin_user)
    names = set(_analyst_tools(session_factory, project, normal_user, caller))

    assert "propose_ontology_operation" in names
    # Deciding runs is the agent acting for an approver: it stays behind
    # agent.tool.write even though the role holds operation.run.execute.
    assert "control_ontology_operation" not in names
    assert "execute_shell" not in names
    assert not names & set(_GENERIC_WRITE_TOOLS)


def test_approver_without_agent_write_cannot_decide_through_the_agent(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    _seed_mixed_project(db_session, project, admin_user)
    withheld = tuple(cap for cap in APPROVER_CAPABILITIES if cap != "agent.tool.write")
    caller = _analyst(db_session, project, normal_user, admin_user, capabilities=withheld)
    names = set(_analyst_tools(session_factory, project, normal_user, caller))

    assert "control_ontology_operation" not in names
    assert "propose_ontology_operation" not in names


def test_approver_with_agent_write_can_decide_through_the_agent(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    _seed_mixed_project(db_session, project, admin_user)
    caller = _analyst(
        db_session, project, normal_user, admin_user, capabilities=APPROVER_CAPABILITIES
    )
    names = set(_analyst_tools(session_factory, project, normal_user, caller))

    assert "control_ontology_operation" in names


def test_caller_without_operation_authority_gets_no_operation_tools(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    _seed_mixed_project(db_session, project, admin_user)
    caller = _analyst(
        db_session,
        project,
        normal_user,
        admin_user,
        capabilities=(
            "project.read",
            "ontology.data.read",
            "agent.use",
            "agent.tool.read",
            "operation.run.read",
        ),
    )
    names = set(_analyst_tools(session_factory, project, normal_user, caller))

    assert "query_ontology" in names
    assert "propose_ontology_operation" not in names
    assert "control_ontology_operation" not in names


def test_operation_authority_without_agent_tool_access_delegates_nothing(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    _seed_mixed_project(db_session, project, admin_user)
    caller = _analyst(
        db_session,
        project,
        normal_user,
        admin_user,
        capabilities=("project.read", "agent.use", "operation.run.propose"),
    )
    names = set(_analyst_tools(session_factory, project, normal_user, caller))

    assert "propose_ontology_operation" not in names


def test_partially_cleared_caller_stays_fail_closed_with_operation_authority(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    record = _seed_mixed_project(db_session, project, admin_user)
    caller = _analyst(db_session, project, normal_user, admin_user)
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_entity(db_session, defined, record.id, "staff")
    db_session.commit()
    names = set(_analyst_tools(session_factory, project, normal_user, caller))

    assert "propose_ontology_operation" not in names
    assert "control_ontology_operation" not in names
    assert "query_ontology" in names


@pytest.mark.asyncio
async def test_operation_tools_check_each_action_capability(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    """Delegation opens the tool; each action still needs its own capability."""

    decision = _seed_mixed_project(db_session, project, admin_user)
    writer = _analyst(
        db_session,
        project,
        normal_user,
        admin_user,
        capabilities=(
            "project.read",
            "ontology.data.read",
            "agent.use",
            "agent.tool.read",
            "agent.tool.write",
            "operation.run.read",
        ),
    )
    context = AgentInvocationContext(
        conversation_id=uuid.uuid4(),
        model_id=None,
        tool_name="propose_ontology_operation",
        tool_call_id=None,
        turn_index=None,
        user_id=normal_user.id,
    )
    propose = ProposeOntologyOperationTool(
        session_factory, project.id, user_id=normal_user.id, auth_user=writer
    )
    propose.set_invocation_context(context)
    proposed = await propose.execute(
        {
            "operation_type_id": "propose_assumption",
            "target_entity_id": str(decision.id),
            "source_refs": [{"kind": "entity", "id": str(decision.id)}],
        }
    )
    assert proposed["ok"] is False
    assert "operation.run.propose" in proposed["error"]

    control = ControlOntologyOperationTool(
        session_factory, project.id, user_id=normal_user.id, auth_user=writer
    )
    control.set_invocation_context(context)
    approved = await control.execute({"action": "approve", "operation_run_id": str(uuid.uuid4())})
    assert approved["ok"] is False
    assert "operation.run.approve" in approved["error"]


@pytest.mark.asyncio
async def test_operation_types_stay_hidden_without_operation_type_read(
    db_session: Session,
    session_factory,
    project: Project,
    normal_user: User,
    admin_user: User,
) -> None:
    decision = _seed_mixed_project(db_session, project, admin_user)
    capabilities = tuple(cap for cap in ANALYST_CAPABILITIES if cap != "operation.type.read")
    caller = _analyst(db_session, project, normal_user, admin_user, capabilities=capabilities)
    propose = _analyst_tools(session_factory, project, normal_user, caller)[
        "propose_ontology_operation"
    ]

    description = propose.schema()["description"]
    assert "propose_assumption" not in description
    assert "operation.type.read" in description

    propose.set_invocation_context(
        AgentInvocationContext(
            conversation_id=uuid.uuid4(),
            model_id=None,
            tool_name="propose_ontology_operation",
            tool_call_id=None,
            turn_index=None,
            user_id=normal_user.id,
        )
    )
    rejected = await propose.execute(
        {
            "operation_type_id": "no_such_operation",
            "target_entity_id": str(decision.id),
            "source_refs": [{"kind": "entity", "id": str(decision.id)}],
        }
    )
    assert rejected["ok"] is False
    assert "propose_assumption" not in rejected["error"]
    assert "operation.type.read" in rejected["error"]

    query = AuthorizedTool(
        QueryOntologyTool(session_factory, project.id, user_id=normal_user.id, auth_user=caller),
        session_factory=session_factory,
        project_id=project.id,
        caller=caller,
    )
    target = await query.execute({"name_query": "Program refresh", "include_operations": True})
    entry = target["entities"][0]
    assert "available_operations" not in entry
    assert entry["available_operations_withheld"].startswith("operation.type.read required")
