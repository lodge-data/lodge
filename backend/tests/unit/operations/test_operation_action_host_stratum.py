from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    STRATUM_WORLD,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    OperationValidationError,
    available_operation_types_for_entity,
    create_operation_run,
    create_operation_type,
)

pytestmark = pytest.mark.unit


def _stateful_type(
    session: Session,
    project: Project,
    *,
    name: str,
    stratum: str,
) -> EntityTypeDefinition:
    row = EntityTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=name,
        display_name=name.replace("_", " ").title(),
        stratum=stratum,
        operational_config={
            "enabled": True,
            "initial_state": "new",
            "states": [
                {"name": "new", "display_name": "New"},
                {"name": "contacted", "display_name": "Contacted"},
            ],
        },
    )
    session.add(row)
    session.flush()
    return row


def _entity(session: Session, project: Project, *, entity_type: str) -> Entity:
    row = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type=entity_type,
        canonical_name="St. Mark Parish",
        properties={},
    )
    session.add(row)
    session.flush()
    return row


def _legacy_operation_type(
    session: Session,
    project: Project,
    *,
    target_entity_type: str,
) -> OntologyOperationTypeDefinition:
    row = OntologyOperationTypeDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="contact_parish",
        display_name="Contact parish",
        target_entity_type=target_entity_type,
        allowed_source_states=["new"],
        resulting_state="contacted",
        approval_policy={},
        execution_adapter="noop",
    )
    session.add(row)
    session.flush()
    return row


def test_a_world_action_cannot_name_states(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    _stateful_type(db_session, project, name="parish", stratum=STRATUM_WORLD)

    with pytest.raises(
        OperationValidationError,
        match="world type, which has no states.*allowed_source_states, resulting_state",
    ):
        create_operation_type(
            db_session,
            project=project,
            name="contact_parish",
            display_name="Contact parish",
            target_entity_type="parish",
            allowed_source_states=["new"],
            resulting_state="contacted",
            approval_policy={},
            execution_adapter="noop",
            actor_id=admin_user.id,
        )


def test_operational_type_can_host_operation_type(
    db_session: Session,
    project: Project,
    admin_user: User,
) -> None:
    _stateful_type(db_session, project, name="outreach_task", stratum=STRATUM_OPERATIONAL)

    operation = create_operation_type(
        db_session,
        project=project,
        name="contact_parish",
        display_name="Contact parish",
        target_entity_type="outreach_task",
        allowed_source_states=["new"],
        resulting_state="contacted",
        approval_policy={},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )

    assert operation.target_entity_type == "outreach_task"


def test_a_world_record_neither_offers_nor_runs_an_action_saved_with_states(
    db_session: Session,
    project: Project,
) -> None:
    _stateful_type(db_session, project, name="parish", stratum=STRATUM_WORLD)
    parish = _entity(db_session, project, entity_type="parish")
    legacy_operation = _legacy_operation_type(db_session, project, target_entity_type="parish")

    assert available_operation_types_for_entity(db_session, entity=parish) == []
    with pytest.raises(OperationValidationError, match="world type with no states"):
        create_operation_run(
            db_session,
            operation_type=legacy_operation,
            target_entity=parish,
        )
