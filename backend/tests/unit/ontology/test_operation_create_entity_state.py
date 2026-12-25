"""Created records honor declared state and relationship direction."""

import pytest
from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyObjectStateTransition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    OperationValidationError,
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.tests.unit.ontology.test_operation_related_entity_state import EFFECT, _run, _setup


def test_create_entity_applies_and_audits_declared_state(
    db_session: Session, project: Project, admin_user
) -> None:
    target, _ = _setup(db_session, project, admin_user)
    operation = create_operation_type(
        db_session,
        project=project,
        name="create_open_request",
        display_name="Create open request",
        target_entity_type="work_order",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        effect_schema={
            "effects": [
                {
                    "kind": "create_entity",
                    "entity_type": "sourcing_request",
                    "canonical_name": "Request",
                    "state": "open",
                }
            ]
        },
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=target,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    entity = db_session.exec(select(Entity).where(Entity.entity_type == "sourcing_request")).one()
    state = db_session.exec(
        select(OntologyObjectState).where(OntologyObjectState.entity_id == entity.id)
    ).one()
    transitions = db_session.exec(
        select(OntologyObjectStateTransition).where(
            OntologyObjectStateTransition.entity_id == entity.id
        )
    ).all()
    assert state.state == "open"
    assert state.updated_by_operation_run_id == run.id
    assert [(t.from_state, t.to_state) for t in transitions] == [(None, "draft"), ("draft", "open")]


def test_create_entity_rejects_undeclared_state(
    db_session: Session, project: Project, admin_user
) -> None:
    _setup(db_session, project, admin_user)
    with pytest.raises(OperationValidationError, match="declared state"):
        create_operation_type(
            db_session,
            project=project,
            name="bad_state",
            display_name="Bad state",
            target_entity_type="work_order",
            effect_schema={
                "effects": [
                    {"kind": "create_entity", "entity_type": "sourcing_request", "state": "unknown"}
                ]
            },
            actor_id=admin_user.id,
        )


def test_existing_from_related_direction_creates_the_expected_relationship(
    db_session: Session, project: Project, admin_user
) -> None:
    target, operation = _setup(db_session, project, admin_user)
    operation.effect_schema = {"effects": [{**EFFECT, "relationship_direction": "from_related"}]}
    db_session.add(operation)
    db_session.flush()
    _run(db_session, target, operation, admin_user, "open")
    request = db_session.exec(select(Entity).where(Entity.entity_type == "sourcing_request")).one()
    relationship = db_session.exec(select(EntityRelationship)).one()
    assert (relationship.from_entity_id, relationship.to_entity_id) == (request.id, target.id)


def test_legacy_undeclared_created_state_fails_before_adapter(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    from backend.modules.ontology.operations import run_execution

    target, operation = _setup(db_session, project, admin_user)
    operation.effect_schema = {
        "effects": [
            {"kind": "create_entity", "entity_type": "sourcing_request", "state": "unknown"}
        ]
    }
    db_session.add(operation)
    db_session.flush()
    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=target,
        parameters={"requests": []},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    called = []
    monkeypatch.setattr(run_execution, "execute_adapter", lambda *a, **kw: called.append(True))
    with pytest.raises(OperationValidationError, match="declared state"):
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
    assert not called
    assert run.status == "failed"
