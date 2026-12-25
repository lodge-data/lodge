"""Ontology agent actions for object state and resolution configuration."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project
from backend.tests.core.agent.test_ontology_tabular_controls import _control_tool, _run
from backend.tests.support.branch_main_writes import main_entity

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("native_scratch_for_small_tests")]


@pytest.fixture(autouse=True)
def _actor_scope(project: Project, admin_user: User):
    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        yield


def _operational_type_with_states(db_session: Session, project: Project) -> None:
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="game",
            display_name="Game",
            stratum="operational",
            operational_config={
                "enabled": True,
                "initial_state": "scheduled",
                "states": [
                    {"name": "scheduled", "display_name": "Scheduled"},
                    {"name": "tickets_open", "display_name": "Tickets Open"},
                    {"name": "selling", "display_name": "Selling"},
                ],
            },
        )
    )
    db_session.commit()


def _game(db_session: Session, project: Project, name: str) -> Entity:
    return main_entity(db_session, project, name=name, entity_type="game")


def test_set_object_states_bulk_initializes_lifecycles(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    from backend.models.knowledge.ontology_operations import OntologyObjectState

    _operational_type_with_states(db_session, project)
    week1 = _game(db_session, project, "W1 vs Notre Dame")
    week9 = _game(db_session, project, "W9 vs Iowa")
    from backend.core.agent.agent_disclosure import agent_hidden_ids
    from backend.modules.assets import AssetKind
    from backend.modules.permissions.data_access.record_admission import visible_ids

    assert db_session.get(Entity, week1.id) is not None
    assert visible_ids(db_session, project.id, AssetKind.ENTITY, [week1.id]) == {week1.id}
    assert not agent_hidden_ids(db_session, project.id, AssetKind.ENTITY, [week1.id])
    tool = _control_tool(session_factory, db_session, project, admin_user)

    result = _run(
        tool,
        {
            "action": "set_object_states",
            "state_assignments": [
                {"entity_id": str(week1.id), "state": "selling"},
                {"entity_id": str(week9.id), "state": "scheduled"},
            ],
        },
    )
    assert "error" not in result, result
    assert result["updated"] == 2
    assert result["by_type"] == {"game": 2}
    assert result["_provenance"]["emitted"] is True

    states = {
        row.entity_id: row.state for row in db_session.exec(select(OntologyObjectState)).all()
    }
    assert states[week1.id] == "selling"
    assert states[week9.id] == "scheduled"


def test_set_object_states_rejects_undeclared_state_atomically(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    from backend.models.knowledge.ontology_operations import OntologyObjectState

    _operational_type_with_states(db_session, project)
    week1 = _game(db_session, project, "W1")
    tool = _control_tool(session_factory, db_session, project, admin_user)

    result = _run(
        tool,
        {
            "action": "set_object_states",
            "state_assignments": [
                {"entity_id": str(week1.id), "state": "selling"},
                {"entity_id": str(week1.id), "state": "sold_out"},
            ],
        },
    )
    assert "error" in result
    assert "state_assignments[1]" in result["error"] and "W1" in result["error"]
    assert db_session.exec(select(OntologyObjectState)).first() is None


def test_set_object_states_operation_set_state_needs_override(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    from backend.models.knowledge.ontology_operations import OntologyObjectState

    _operational_type_with_states(db_session, project)
    week1 = _game(db_session, project, "W1")
    db_session.add(
        OntologyObjectState(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=week1.id,
            entity_type="game",
            state="tickets_open",
            state_context={},
            updated_by_operation_run_id=uuid.uuid4(),
        )
    )
    db_session.commit()
    tool = _control_tool(session_factory, db_session, project, admin_user)

    payload = {
        "action": "set_object_states",
        "state_assignments": [{"entity_id": str(week1.id), "state": "selling"}],
    }
    refused = _run(tool, payload)
    assert "error" in refused and "allow_override" in refused["error"]

    allowed = _run(tool, {**payload, "allow_override": True})
    assert "error" not in allowed, allowed
    row = db_session.exec(select(OntologyObjectState)).one()
    db_session.refresh(row)
    assert row.state == "selling"
    assert row.updated_by_operation_run_id is None


def test_set_object_states_forks_main_entity_in_branch_scope(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    from backend.core.ontology.branch_scope import project_branch_scope

    _operational_type_with_states(db_session, project)
    week1 = _game(db_session, project, "W1")
    tool = _control_tool(session_factory, db_session, project, admin_user)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="sandbox state probe",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()

    with project_branch_scope(branch.id):
        result = _run(
            tool,
            {
                "action": "set_object_states",
                "state_assignments": [{"entity_id": str(week1.id), "state": "selling"}],
            },
        )
    assert "error" not in result, result
    assert result["updated"] == 1
    with project_branch_scope(branch.id):
        branch_entity = db_session.get(Entity, uuid.UUID(result["entities"][0]["entity_id"]))
        assert branch_entity is not None
        assert branch_entity.project_branch_id == branch.id
    assert db_session.get(Entity, week1.id).project_branch_id is None


def test_set_object_states_type_filter_skips_a_fork_in_its_main_state(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    """A branch fork with no state row of its own is in Main's state, not unset.

    Before, the filter form listed the fork as stateless and pushed it back to
    the initial state, overwriting the state Main holds for it.
    """
    from backend.core.ontology.branch_scope import project_branch_scope
    from backend.models.knowledge.ontology_operations import OntologyObjectState
    from backend.modules.ontology.operations.object_state import (
        current_state_for_entity,
        ensure_branch_entity,
    )

    _operational_type_with_states(db_session, project)
    week1 = _game(db_session, project, "W1")
    tool = _control_tool(session_factory, db_session, project, admin_user)
    on_main = _run(
        tool,
        {
            "action": "set_object_states",
            "state_assignments": [{"entity_id": str(week1.id), "state": "selling"}],
        },
    )
    assert "error" not in on_main, on_main
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="fork state probe",
        clock_at=utcnow(),
    )
    db_session.add(branch)
    db_session.commit()
    with project_branch_scope(branch.id):
        fork_id = ensure_branch_entity(db_session, week1).id
        db_session.commit()

    with project_branch_scope(branch.id):
        result = _run(tool, {"action": "set_object_states", "entity_type": "game"})
        fork = db_session.get(Entity, fork_id)
        assert fork is not None
        fork_state = current_state_for_entity(db_session, fork)
        fork_rows = db_session.exec(
            select(OntologyObjectState).where(OntologyObjectState.entity_id == fork_id)
        ).all()

    assert result["updated_count"] == 0, result
    assert result["remaining_unset"] == 0
    assert fork_state == "selling"
    assert fork_rows == []


def test_configure_resolution_creates_versioned_contract(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from backend.models.knowledge.identity_resolution import EntityResolutionContract

    _operational_type_with_states(db_session, project)
    monkeypatch.setenv("LODGE_ENTITY_ENCODER_MODEL", "encoder-test")
    monkeypatch.setenv("LODGE_ENTITY_ENCODER_MODEL_VERSION", "encoder-test-v1")
    tool = _control_tool(session_factory, db_session, project, admin_user)

    first = _run(
        tool,
        {
            "action": "configure_resolution",
            "entity_type_name": "game",
            "strategy": "probabilistic_auto",
        },
    )
    assert "error" not in first, first
    assert first["version"] == 1
    assert first["_provenance"]["emitted"] is True

    second = _run(
        tool,
        {
            "action": "configure_resolution",
            "entity_type_name": "game",
            "strategy": "probabilistic_auto",
            "review_mode": "manual",
        },
    )
    assert "error" not in second, second
    assert second["version"] == 2

    rows = db_session.exec(select(EntityResolutionContract)).all()
    assert len(rows) == 2
    enabled = [row for row in rows if row.enabled]
    assert len(enabled) == 1 and enabled[0].version == 2

    listing = _run(tool, {"action": "list_resolution_contracts"})
    assert listing["count"] == 1
    assert listing["contracts"][0]["entity_type"] == "game"
    assert listing["contracts"][0]["resolution_profile"] == "structured_probabilistic"
    assert listing["contracts"][0]["matching_method"] == (
        "Categorical adjudication; scorer availability checked before running"
    )
    assert listing["options"]["review_modes"] == ["manual", "llm"]


def test_configure_resolution_surfaces_validator_errors(
    session_factory,
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    _operational_type_with_states(db_session, project)
    tool = _control_tool(session_factory, db_session, project, admin_user)

    result = _run(
        tool,
        {
            "action": "configure_resolution",
            "entity_type_name": "game",
            "strategy": "not_a_strategy",
        },
    )
    assert "error" in result
    assert "strategy" in result["error"].lower()
