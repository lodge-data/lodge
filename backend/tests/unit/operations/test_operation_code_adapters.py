"""Operations backed by sandboxed code, and cooperative cancellation."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OPERATION_ADAPTERS
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
)
from backend.modules.ontology.operations.errors import OperationValidationError

pytestmark = pytest.mark.unit


def _seed(session: Session, project: Project) -> Entity:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="church",
            display_name="Church",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "drafting",
                "states": [{"name": "drafting", "display_name": "Drafting"}],
            },
        )
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="church",
        canonical_name="Grace Church",
    )
    session.add(entity)
    session.flush()
    return entity


def test_both_code_adapters_are_offerable(project: Project) -> None:
    """Agents and functions can back an operation, not only notify or email."""
    assert "function" in OPERATION_ADAPTERS
    assert "agent_task" in OPERATION_ADAPTERS
    assert "model_inference" in OPERATION_ADAPTERS
    assert "media_comparison" in OPERATION_ADAPTERS


def test_a_code_adapter_must_name_what_it_runs(
    db_session: Session, project: Project, admin_user
) -> None:
    """Caught at definition time; discovered at execution it is an operation
    that always fails."""
    _seed(db_session, project)
    with pytest.raises(OperationValidationError) as excinfo:
        create_operation_type(
            db_session,
            project=project,
            name="scores_nothing",
            display_name="Scores nothing",
            target_entity_type="church",
            execution_adapter="function",
            adapter_config={},
            actor_id=admin_user.id,
        )
    assert "function_id" in str(excinfo.value)

    with pytest.raises(OperationValidationError) as excinfo:
        create_operation_type(
            db_session,
            project=project,
            name="judges_nothing",
            display_name="Judges nothing",
            target_entity_type="church",
            execution_adapter="agent_task",
            adapter_config={},
            actor_id=admin_user.id,
        )
    assert "agent_task_id" in str(excinfo.value)


def test_cancelling_an_executing_run_requests_rather_than_claims(
    db_session: Session, project: Project, admin_user
) -> None:
    """Flipping the status would claim work stopped that has not stopped.

    A worker mid-flight would then write a terminal status straight over the
    cancellation, and the operator who cancelled would watch the run report
    success.
    """
    from backend.modules.ontology.operations import cancel_operation_run

    entity = _seed(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="long_running",
        display_name="Long running",
        target_entity_type="church",
        approval_policy={
            "requires_approval": False,
            "allow_auto_execute": True,
            "required_role": "editor",
        },
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    run.status = "executing"
    db_session.add(run)
    db_session.flush()

    cancel_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.flush()

    # Still executing, but the request is recorded for the worker to observe.
    assert run.status == "executing"
    assert run.cancel_requested_at is not None


def test_a_worker_that_finishes_after_a_cancel_does_not_report_success(
    db_session: Session, project: Project, admin_user
) -> None:
    """The compare-and-set. Without it the later writer silently wins."""
    from backend.modules.ontology.operations import execute_operation_run

    entity = _seed(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="races_the_cancel",
        display_name="Races the cancel",
        target_entity_type="church",
        approval_policy={
            "requires_approval": False,
            "allow_auto_execute": True,
            "required_role": "editor",
        },
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    # Cancellation was requested while the adapter was in flight.
    run.cancel_requested_at = datetime.now(timezone.utc)
    db_session.add(run)
    db_session.flush()

    result = execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.flush()

    assert result.status == "cancelled"
    assert result.error is None

    from backend.models.events.domain_events import DomainEvent

    verbs = {
        event.verb
        for event in db_session.exec(
            select(DomainEvent).where(DomainEvent.asset_id == entity.id)
        ).all()
    }
    assert "ontology.operation.cancelled" in verbs
    assert "ontology.operation.succeeded" not in verbs


def test_an_operation_outcome_names_the_action_it_ran(
    db_session: Session, project: Project, admin_user
) -> None:
    """Activity feeds read the outcome as "ran Expedite part", not an id."""
    from backend.models.events.domain_events import DomainEvent
    from backend.modules.ontology.operations import execute_operation_run

    entity = _seed(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="expedite_part",
        display_name="Expedite part",
        target_entity_type="church",
        approval_policy={
            "requires_approval": False,
            "allow_auto_execute": True,
            "required_role": "editor",
        },
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.flush()

    [succeeded] = db_session.exec(
        select(DomainEvent)
        .where(DomainEvent.asset_id == entity.id)
        .where(DomainEvent.verb == "ontology.operation.succeeded")
    ).all()
    assert succeeded.actor_id == admin_user.id
    assert succeeded.payload["operation"] == "expedite_part"
    assert succeeded.payload["operation_display_name"] == "Expedite part"
