"""Available-operation discovery matches the execution state gate.

Live bug: ``query_ontology`` with ``include_operations`` advertised zero
operations for entities whose type had active operations. Discovery must
apply the exact state semantics of execution (``policy_decision``): empty
``allowed_source_states`` means ANY state - the entity-type editor writes
``[]`` for "Any state" - and an entity with no state row (never entered
the machine) is evaluated at the state ``ensure_object_state`` would
assign it (the type's initial state). Discovery must never advertise what
execution rejects, and must advertise what execution accepts.
"""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

import pytest
from sqlmodel import Session, select

from backend.core.agent.ontology_query_tool import QueryOntologyTool
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    OperationPolicyError,
    approval_outcome,
    available_operation_types_for_entity,
    create_operation_run,
    create_operation_type,
    list_operation_types,
)
from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user

pytestmark = pytest.mark.unit


def _person_type(session: Session, project: Project) -> None:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="person",
            display_name="Person",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "new",
                "states": [
                    {"name": "new", "display_name": "New"},
                    {"name": "contacted", "display_name": "Contacted"},
                ],
            },
        )
    )
    session.commit()


def _person(session: Session, project: Project) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada Lovelace",
        properties={},
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def _operation(
    session: Session,
    project: Project,
    admin_user: User,
    *,
    name: str,
    allowed_source_states: list[str],
):
    return create_operation_type(
        session,
        project=project,
        name=name,
        display_name=name.replace("_", " ").title(),
        target_entity_type="person",
        allowed_source_states=allowed_source_states,
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )


def _seed_operations(session: Session, project: Project, admin_user: User) -> None:
    # The editor writes [] for "Any state".
    _operation(session, project, admin_user, name="profile_contact", allowed_source_states=[])
    _operation(session, project, admin_user, name="qualify_contact", allowed_source_states=["new"])
    _operation(
        session,
        project,
        admin_user,
        name="follow_up_contact",
        allowed_source_states=["contacted"],
    )
    session.commit()


def _state_rows(session: Session, entity: Entity) -> list[OntologyObjectState]:
    return list(
        session.exec(
            select(OntologyObjectState).where(OntologyObjectState.entity_id == entity.id)
        ).all()
    )


def test_stateless_entity_advertises_any_state_and_initial_state_operations(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """An entity that never entered the state machine matches any-state
    operations ([]) plus operations allowing the type's initial state,
    and discovery itself must not create a state row."""
    _person_type(db_session, project)
    _seed_operations(db_session, project, admin_user)
    entity = _person(db_session, project)
    assert _state_rows(db_session, entity) == []

    names = {
        operation_type.name
        for operation_type in available_operation_types_for_entity(db_session, entity=entity)
    }

    assert names == {"profile_contact", "qualify_contact"}
    assert _state_rows(db_session, entity) == []


def test_entity_with_state_row_advertises_operations_for_its_current_state(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """A state row wins over the initial state: []-operations stay
    available in every state, state-gated operations follow the row."""
    _person_type(db_session, project)
    _seed_operations(db_session, project, admin_user)
    entity = _person(db_session, project)
    db_session.add(
        OntologyObjectState(
            tenant_id=entity.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type="person",
            state="contacted",
            state_context={},
        )
    )
    db_session.commit()

    names = {
        operation_type.name
        for operation_type in available_operation_types_for_entity(db_session, entity=entity)
    }

    assert names == {"profile_contact", "follow_up_contact"}


def test_discovery_agrees_with_execution_state_gate(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """Consistency contract: every hidden operation is rejected by the run
    state gate, every advertised operation passes it."""
    _person_type(db_session, project)
    _seed_operations(db_session, project, admin_user)
    entity = _person(db_session, project)

    by_name = {
        operation_type.name: operation_type
        for operation_type in available_operation_types_for_entity(db_session, entity=entity)
    }
    seeded = {
        op.name: op
        for op in list_operation_types(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            target_entity_type="person",
        )
    }
    hidden = {name for name in seeded if name not in by_name}
    assert hidden == {"follow_up_contact"}
    with pytest.raises(OperationPolicyError):
        create_operation_run(
            db_session,
            operation_type=seeded["follow_up_contact"],
            target_entity=entity,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
    for name in by_name:
        run = create_operation_run(
            db_session,
            operation_type=seeded[name],
            target_entity=entity,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        assert run.status in {"approved", "pending_approval"}


@pytest.mark.asyncio
async def test_query_ontology_include_operations_lists_stateless_entity_operations(
    db_session: Session, project: Project, admin_user: User
) -> None:
    """The live-bug surface: the agent's query_ontology tool must surface
    the available operations for entities that never entered the machine."""
    _person_type(db_session, project)
    _seed_operations(db_session, project, admin_user)
    entity = _person(db_session, project)
    assert _state_rows(db_session, entity) == []

    @contextmanager
    def factory() -> Iterator[Session]:
        with (
            tenant_scope(project.tenant_id),
            principal_scope(AccessPrincipal("user", str(admin_user.id))),
        ):
            yield db_session

    tool = QueryOntologyTool(
        factory, project.id, user_id=admin_user.id, auth_user=auth_user(admin_user)
    )
    result = await tool.execute({"name_query": "Ada", "include_operations": True})

    assert result["total"] == 1
    operations = result["entities"][0]["available_operations"]
    assert {operation["name"] for operation in operations} == {
        "profile_contact",
        "qualify_contact",
    }


def test_an_action_says_that_approval_saves_the_change() -> None:
    plain = approval_outcome(OntologyOperationTypeDefinition(execution_adapter="noop"))
    assert "saved back to that system" in plain and "noop" not in plain
    emailed = approval_outcome(OntologyOperationTypeDefinition(execution_adapter="email"))
    assert emailed.startswith(plain) and "email" in emailed
