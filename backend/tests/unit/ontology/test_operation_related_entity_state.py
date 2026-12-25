"""A collection effect can govern the lifecycle of each related object."""

from __future__ import annotations

import pytest
from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyObjectStateTransition,
)
from backend.models.knowledge.relationship_type_definitions import (
    CARDINALITY_MANY_TO_ONE,
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    OperationValidationError,
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.effect_validation import validate_effect_schema

pytestmark = pytest.mark.unit

EFFECT = {
    "kind": "upsert_related_entities",
    "parameter": "requests",
    "entity_type": "sourcing_request",
    "identity_field": "name",
    "canonical_name_field": "name",
    "relationship_type": "request_for_work_order",
    "state_item_field": "status",
    "properties": {"rationale": {"item_field": "rationale"}},
}


def _setup(session: Session, project: Project, admin_user):
    session.add_all(
        [
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="work_order",
                display_name="Work order",
                stratum=STRATUM_OPERATIONAL,
                operational_config={"enabled": True, "initial_state": "ready", "states": ["ready"]},
            ),
            EntityTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="sourcing_request",
                display_name="Sourcing request",
                stratum=STRATUM_OPERATIONAL,
                operational_config={
                    "enabled": True,
                    "initial_state": "draft",
                    "states": ["draft", "open", "cancelled"],
                },
            ),
            RelationshipTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name="request_for_work_order",
                display_name="Request for work order",
                from_entity_type="sourcing_request",
                to_entity_type="work_order",
                cardinality=CARDINALITY_MANY_TO_ONE,
                properties=[],
            ),
        ]
    )
    session.commit()
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="work_order",
        canonical_name="Build 120 units",
        properties={},
    )
    session.add(target)
    session.commit()
    session.refresh(target)
    operation_type = create_operation_type(
        session,
        project=project,
        name="make_sourcing_request",
        display_name="Make sourcing request",
        target_entity_type="work_order",
        parameter_schema={"type": "object", "properties": {"requests": {"type": "array"}}},
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        effect_schema={"version": 1, "effects": [EFFECT]},
        actor_id=admin_user.id,
    )
    return target, operation_type


def _run(session: Session, target: Entity, operation_type, admin_user, status: str):
    run = create_operation_run(
        session,
        operation_type=operation_type,
        target_entity=target,
        parameters={
            "requests": [
                {"name": "Source 40 amplifiers", "status": status, "rationale": "Shortage"}
            ]
        },
        actor_id=admin_user.id,
        proposed_by_kind="managed_pipeline",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execute_operation_run(
        session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    session.commit()
    return run


def test_related_request_state_is_persisted_and_audited(
    db_session: Session, project: Project, admin_user
) -> None:
    target, operation_type = _setup(db_session, project, admin_user)
    first = _run(db_session, target, operation_type, admin_user, "open")
    request = db_session.exec(select(Entity).where(Entity.entity_type == "sourcing_request")).one()
    state = db_session.exec(
        select(OntologyObjectState).where(OntologyObjectState.entity_id == request.id)
    ).one()
    assert state.state == "open"
    assert state.updated_by_operation_run_id == first.id
    assert request.properties["rationale"] == "Shortage"

    _run(db_session, target, operation_type, admin_user, "cancelled")
    db_session.refresh(state)
    assert state.state == "cancelled"
    requests = db_session.exec(select(Entity).where(Entity.entity_type == "sourcing_request")).all()
    assert len(requests) == 1
    transitions = db_session.exec(
        select(OntologyObjectStateTransition).where(
            OntologyObjectStateTransition.entity_id == request.id
        )
    ).all()
    assert [(row.from_state, row.to_state) for row in transitions] == [
        (None, "draft"),
        ("draft", "open"),
        ("open", "cancelled"),
    ]
    _run(db_session, target, operation_type, admin_user, "cancelled")
    assert (
        len(
            db_session.exec(
                select(OntologyObjectStateTransition).where(
                    OntologyObjectStateTransition.entity_id == request.id
                )
            ).all()
        )
        == 3
    )


def test_invalid_related_state_is_rejected_before_writes(
    db_session: Session, project: Project, admin_user
) -> None:
    target, operation_type = _setup(db_session, project, admin_user)
    with pytest.raises(OperationValidationError, match="must name a declared state"):
        _run(db_session, target, operation_type, admin_user, "unknown")
    db_session.rollback()
    requests = db_session.exec(select(Entity).where(Entity.entity_type == "sourcing_request")).all()
    assert requests == []


def test_state_item_field_requires_a_valid_name_and_operational_type(
    db_session: Session, project: Project, admin_user
) -> None:
    _setup(db_session, project, admin_user)
    invalid = dict(EFFECT, state_item_field="")
    with pytest.raises(OperationValidationError, match="state_item_field must be a field name"):
        validate_effect_schema(
            db_session,
            project=project,
            target_entity_type="work_order",
            effect_schema={"effects": [invalid]},
        )

    related_type = db_session.exec(
        select(EntityTypeDefinition).where(EntityTypeDefinition.name == "sourcing_request")
    ).one()
    related_type.operational_config = {}
    db_session.add(related_type)
    db_session.flush()
    with pytest.raises(
        OperationValidationError, match="requires an operational related entity type"
    ):
        validate_effect_schema(
            db_session,
            project=project,
            target_entity_type="work_order",
            effect_schema={"effects": [EFFECT]},
        )


def _fixed_state_effect(state: str) -> dict:
    effect = {key: value for key, value in EFFECT.items() if key != "state_item_field"}
    return {**effect, "state": state}


def test_a_fixed_state_starts_every_new_item_in_it(
    db_session: Session, project: Project, admin_user
) -> None:
    target, _ = _setup(db_session, project, admin_user)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="open_sourcing_request",
        display_name="Open sourcing request",
        target_entity_type="work_order",
        parameter_schema={"type": "object", "properties": {"requests": {"type": "array"}}},
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        effect_schema={"version": 1, "effects": [_fixed_state_effect("open")]},
        actor_id=admin_user.id,
    )

    run = _run(db_session, target, operation_type, admin_user, "ignored")

    request = db_session.exec(select(Entity).where(Entity.entity_type == "sourcing_request")).one()
    state = db_session.exec(
        select(OntologyObjectState).where(OntologyObjectState.entity_id == request.id)
    ).one()
    assert state.state == "open"
    assert state.updated_by_operation_run_id == run.id
    assert run.result["graph_effects"]["applied"][0]["entities"][0]["state"] == "open"


@pytest.mark.parametrize(
    ("effect", "message"),
    [
        ({**EFFECT, "state": "open"}, "sets both state and state_item_field"),
        (_fixed_state_effect("closed"), "must name a declared state of 'sourcing_request'"),
    ],
)
def test_a_fixed_state_must_be_one_state_of_an_operational_type(
    db_session: Session, project: Project, admin_user, effect, message
) -> None:
    _setup(db_session, project, admin_user)

    with pytest.raises(OperationValidationError, match=message):
        validate_effect_schema(
            db_session,
            project=project,
            target_entity_type="work_order",
            effect_schema={"version": 1, "effects": [effect]},
        )
