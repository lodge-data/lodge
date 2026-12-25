"""Action types on a branch validate against the branch's copy of their type.

A branch that declares workflow states on an entity type must be able to
attach actions that use those states, even while Main's copy of the type
declares none yet. Main, and every other branch, keep seeing Main's copy.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.ontology.branch_scope_sql import (
    branch_overlay_predicate_sql,
    branch_scope_sql_params,
)
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_types.crud import update_type_definition
from backend.modules.ontology.operations import OperationValidationError, create_operation_type
from backend.modules.ontology.operations.object_state import active_entity_type_named
from backend.modules.project_branches.service import create_project_branch

pytestmark = pytest.mark.unit

_TRIP_STATES = {
    "enabled": True,
    "initial_state": "planned",
    "states": [
        {"name": "planned", "display_name": "Planned"},
        {"name": "approved", "display_name": "Approved"},
    ],
}


def _main_trip_type_without_states(session: Session, project: Project) -> EntityTypeDefinition:
    row = EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="team_trip",
        display_name="Team trip",
        stratum=STRATUM_OPERATIONAL,
        operational_config={"enabled": True},
    )
    session.add(row)
    session.commit()
    session.refresh(row)
    return row


def _branch(session: Session, project: Project, admin_user) -> uuid.UUID:
    branch = create_project_branch(
        session,
        project=project,
        name=f"Trip actions {uuid.uuid4().hex}",
        actor_id=admin_user.id,
    )
    session.commit()
    return branch.id


def _declare_states_on_branch(
    session: Session, main_type: EntityTypeDefinition, branch_id: uuid.UUID
) -> None:
    with project_branch_scope(branch_id):
        update_type_definition(session, type_id=main_type.id, operational_config=_TRIP_STATES)
        session.commit()


def _approve_trip(session: Session, project: Project, admin_user):
    return create_operation_type(
        session,
        project=project,
        name="approve_trip",
        display_name="Approve trip",
        target_entity_type="team_trip",
        allowed_source_states=["planned"],
        resulting_state="approved",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        actor_id=admin_user.id,
    )


def test_branch_action_uses_states_declared_on_the_branch_copy(
    db_session: Session, project: Project, admin_user
) -> None:
    main_type = _main_trip_type_without_states(db_session, project)
    branch_id = _branch(db_session, project, admin_user)
    _declare_states_on_branch(db_session, main_type, branch_id)

    with project_branch_scope(branch_id):
        action = _approve_trip(db_session, project, admin_user)

    assert action.allowed_source_states == ["planned"]
    assert action.resulting_state == "approved"


def test_main_still_rejects_states_only_a_branch_declared(
    db_session: Session, project: Project, admin_user
) -> None:
    main_type = _main_trip_type_without_states(db_session, project)
    branch_id = _branch(db_session, project, admin_user)
    _declare_states_on_branch(db_session, main_type, branch_id)

    with pytest.raises(OperationValidationError, match="no operational states"):
        _approve_trip(db_session, project, admin_user)


def test_another_branch_never_sees_a_sibling_branch_copy(
    db_session: Session, project: Project, admin_user
) -> None:
    main_type = _main_trip_type_without_states(db_session, project)
    _declare_states_on_branch(db_session, main_type, _branch(db_session, project, admin_user))
    sibling = _branch(db_session, project, admin_user)

    with project_branch_scope(sibling):
        seen = active_entity_type_named(
            db_session, tenant_id=project.tenant_id, project_id=project.id, name="team_trip"
        )

    assert seen is not None
    assert seen.project_branch_id is None
    assert "states" not in seen.operational_config


def test_branch_reads_hide_the_main_row_its_working_copy_replaced(
    db_session: Session, project: Project, admin_user
) -> None:
    main_type = _main_trip_type_without_states(db_session, project)
    branch_id = _branch(db_session, project, admin_user)
    _declare_states_on_branch(db_session, main_type, branch_id)

    with project_branch_scope(branch_id):
        visible = db_session.exec(
            select(EntityTypeDefinition).where(
                EntityTypeDefinition.project_id == project.id,
                EntityTypeDefinition.name == "team_trip",
            )
        ).all()

    assert [row.project_branch_id for row in visible] == [branch_id]
    assert visible[0].operational_config == _TRIP_STATES


def test_raw_sql_type_reads_hide_the_main_row_its_working_copy_replaced(
    db_session: Session, project: Project, admin_user
) -> None:
    main_type = _main_trip_type_without_states(db_session, project)
    branch_id = _branch(db_session, project, admin_user)
    _declare_states_on_branch(db_session, main_type, branch_id)

    with project_branch_scope(branch_id):
        predicate = branch_overlay_predicate_sql(
            "definition", table="entity_type_definitions", resource_kind="entity_type"
        )
        owners = (
            db_session.execute(
                text(
                    "SELECT definition.project_branch_id FROM entity_type_definitions definition "
                    f"WHERE definition.project_id = :project_id AND definition.name = 'team_trip' "
                    f"AND {predicate}"
                ),
                {"project_id": project.id, **branch_scope_sql_params()},
            )
            .scalars()
            .all()
        )

    assert owners == [branch_id]
