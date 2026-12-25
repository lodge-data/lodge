"""Every path that deprecates an entity type asks about other projects that use it.

Deprecating a type directly is refused until the caller acknowledges the
relationship types and mappings of other projects that name it. An OWL import
that brings the type in deprecated, an agent's deprecate action, and a branch
merge that carries a deprecation or a delete to Main, ask the same question.
"""

from __future__ import annotations

import asyncio

import pytest
from rdflib import OWL, RDF, Graph, Literal
from sqlmodel import Session, col, select

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.agent.ontology_workspace import OntologyWorkspaceControlTool
from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.workspaces.ontology import OntologyWorkspace
from backend.modules.ontology.entity_types import (
    create_type_definition,
    delete_type_definition,
    deprecate_type_definition,
)
from backend.modules.ontology.foreign_inbound import TypeDependentsError
from backend.modules.ontology.owl.importer import parse_graph
from backend.modules.ontology.owl.namespace import tenant_namespace
from backend.modules.project_branches.branches import enqueue_branch_run
from backend.modules.project_branches.merge import (
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
)
from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user
from backend.tests.integration.branches.branch_merge_helpers import commit_kinds, new_branch
from backend.tests.support.branch_worker import branch_worker_scope
from backend.tests.support.cross_project_world import build_world

pytestmark = pytest.mark.integration


def _deprecated_team_graph(tenant_id) -> Graph:
    graph = Graph()
    team = tenant_namespace(tenant_id)["types/team"]
    graph.add((team, RDF.type, OWL.Class))
    graph.add((team, OWL.deprecated, Literal(True)))
    return graph


def _main_team(session: Session, world) -> EntityTypeDefinition:
    session.expire_all()
    return session.exec(
        select(EntityTypeDefinition).where(
            col(EntityTypeDefinition.project_id) == world.owner.id,
            col(EntityTypeDefinition.name) == "team",
            col(EntityTypeDefinition.project_branch_id).is_(None),
        )
    ).one()


def test_owl_import_of_a_deprecated_type_lists_other_projects_until_acknowledged(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    graph = _deprecated_team_graph(world.owner.tenant_id)

    with pytest.raises(TypeDependentsError, match="relationship type 'plays_for'") as refused:
        parse_graph(
            db_session, tenant_id=world.owner.tenant_id, project_id=world.owner.id, graph=graph
        )
    assert [item.project_id for item in refused.value.dependents] == [world.home.id]
    db_session.rollback()

    report = parse_graph(
        db_session,
        tenant_id=world.owner.tenant_id,
        project_id=world.owner.id,
        graph=graph,
        acknowledge_dependents=True,
    )
    db_session.commit()
    assert report.types_created == ["team"]
    assert _main_team(db_session, world).deprecated_at is not None


def _branch_deprecating_team(session: Session, world):
    team = create_type_definition(
        session,
        tenant_id=world.owner.tenant_id,
        project_id=world.owner.id,
        name="team",
        display_name="Team",
    )
    session.commit()
    branch = new_branch(session, world.owner)
    with project_branch_scope(branch.id):
        # The branch's own deprecation is acknowledged; the merge asks again for Main.
        deprecate_type_definition(session, team.id, acknowledge_dependents=True)
        session.commit()
    commit_kinds(session, branch, {"entity_type"})
    return branch


def _merge(session: Session, branch, *, acknowledged: bool):
    run = enqueue_branch_run(
        session,
        branch=branch,
        action="merge",
        actor_id=None,
        acknowledge_type_dependents=acknowledged,
    )
    session.commit()
    claimed = claim_branch_run(session, run_id=run.id)
    assert claimed is not None
    with branch_worker_scope(session):
        report = execute_branch_run(session, run=claimed)
        complete_branch_run(session, run=claimed, lease_token=claimed.lease_token, report=report)
    return report


def test_a_merge_that_deprecates_a_used_type_is_refused_until_acknowledged(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    branch = _branch_deprecating_team(db_session, world)

    with pytest.raises(TypeDependentsError, match="relationship type 'plays_for'"):
        _merge(db_session, branch, acknowledged=False)
    db_session.rollback()
    assert _main_team(db_session, world).deprecated_at is None


def test_an_acknowledged_merge_deprecates_the_used_type(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    branch = _branch_deprecating_team(db_session, world)

    _merge(db_session, branch, acknowledged=True)

    assert _main_team(db_session, world).deprecated_at is not None


def _owner_team(session: Session, world) -> EntityTypeDefinition:
    team = create_type_definition(
        session,
        tenant_id=world.owner.tenant_id,
        project_id=world.owner.id,
        name="team",
        display_name="Team",
    )
    session.commit()
    return team


def test_deprecating_or_deleting_a_used_type_directly_is_refused_until_acknowledged(
    db_session: Session, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    team = _owner_team(db_session, world)

    with pytest.raises(TypeDependentsError, match="acknowledge_dependents=true to deprecate"):
        deprecate_type_definition(db_session, team.id)
    with pytest.raises(TypeDependentsError, match="acknowledge_dependents=true to delete"):
        delete_type_definition(db_session, team.id)
    db_session.rollback()
    assert _main_team(db_session, world).deprecated_at is None

    deprecate_type_definition(db_session, team.id, acknowledge_dependents=True)
    db_session.commit()
    assert _main_team(db_session, world).deprecated_at is not None


def _agent(session_factory, db_session: Session, world, admin_user) -> OntologyWorkspaceControlTool:
    workspace = OntologyWorkspace(
        tenant_id=world.owner.tenant_id,
        project_id=world.owner.id,
        name="Ontology Studio",
        created_by=admin_user.id,
    )
    db_session.add(workspace)
    db_session.commit()
    tool = OntologyWorkspaceControlTool(
        session_factory,
        world.owner.id,
        user_id=admin_user.id,
        auth_user=auth_user(admin_user),
        fallback_workspace_id=str(workspace.id),
    )
    tool.set_invocation_context(
        AgentInvocationContext(
            conversation_id=None,
            model_id="codex-test",
            tool_name=tool.name(),
            tool_call_id="call-test",
            turn_index=0,
            user_id=admin_user.id,
        )
    )
    return tool


def test_an_agent_deprecation_of_a_used_type_returns_the_dependents_as_an_error(
    db_session: Session, session_factory, project, admin_user
) -> None:
    world = build_world(db_session, project, admin_user.id)
    _owner_team(db_session, world)
    tool = _agent(session_factory, db_session, world, admin_user)

    refused = asyncio.run(tool.execute({"action": "deprecate_entity_type", "name": "team"}))

    assert "relationship type 'plays_for'" in refused["error"]
    assert "acknowledge_dependents=true" in refused["error"]
    db_session.rollback()
    assert _main_team(db_session, world).deprecated_at is None

    acknowledged = asyncio.run(
        tool.execute(
            {"action": "deprecate_entity_type", "name": "team", "acknowledge_dependents": True}
        )
    )

    assert "error" not in acknowledged
    assert _main_team(db_session, world).deprecated_at is not None
