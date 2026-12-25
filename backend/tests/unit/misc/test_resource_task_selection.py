from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.runtime import Claimed
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.execution_worker import (
    claim_operation_execution,
    record_execution_failure,
)
from backend.modules.ontology.operations.object_state import (
    active_entity_type_for_entity,
    current_state_for_entity,
    ensure_object_state,
    record_state_transition,
)
from backend.modules.ontology.operations.resource_task import execute_resource_task
from backend.tests.unit.operations.test_operation_resource_task import _entities


def test_frozen_selector_fails_instead_of_substituting_an_available_actor(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    target, selected, alternative = _entities(db_session, project)
    _add_reserved_state(db_session, selected)
    operation = create_operation_type(
        db_session,
        project=project,
        name="dispatch_frozen_observer",
        display_name="Dispatch frozen observer",
        target_entity_type="taskable_asset",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="resource_task",
        adapter_config={
            "roles": [
                {
                    "name": "observer",
                    "selector": {
                        "entity_types": ["taskable_asset"],
                        "capability_property": "physical_capabilities",
                        "required_capabilities": ["inspect", "navigate"],
                    },
                    "required_states": ["running"],
                    "reservation": {
                        "state": "reserved",
                        "on_success": "running",
                        "on_failure": "running",
                        "on_cancel": "running",
                    },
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
    monkeypatch.setattr(
        "backend.modules.ontology.operations.worker_dispatch.schedule_operation_worker",
        lambda *_args, **_kwargs: None,
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.commit()
    assert run.result["roles"] == {"observer": [str(selected.id)]}
    assert current_state_for_entity(db_session, selected) == "reserved"

    alternative_state = ensure_object_state(db_session, alternative)
    record_state_transition(
        db_session,
        object_state=alternative_state,
        entity=alternative,
        to_state="running",
        actor_kind="system",
    )
    selected_state = ensure_object_state(db_session, selected)
    record_state_transition(
        db_session,
        object_state=selected_state,
        entity=selected,
        to_state="stuck",
        actor_kind="system",
    )
    db_session.commit()
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        execute_resource_task(db_session, run_id=run.id)

    db_session.refresh(run)
    assert run.status == "failed"
    assert "frozen assignment is no longer eligible" in (run.error or "")
    assert run.result["role_reservation_release"]["observer"] == [
        {
            "entity_id": str(selected.id),
            "reserved_state": "reserved",
            "released_state": None,
            "status": "ownership_changed",
        }
    ]
    assert current_state_for_entity(db_session, alternative) == "running"
    assert current_state_for_entity(db_session, selected) == "stuck"


def test_role_reservation_blocks_second_task_and_releases_after_success(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    target, resource, _alternative = _entities(db_session, project)
    _add_reserved_state(db_session, resource)
    operation = create_operation_type(
        db_session,
        project=project,
        name="dispatch_exclusive_resource",
        display_name="Dispatch exclusive resource",
        target_entity_type="taskable_asset",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="resource_task",
        adapter_config={
            "roles": [
                {
                    "name": "resource",
                    "entity_refs": [f"entity:{resource.id}"],
                    "required_states": ["running"],
                    "reservation": {
                        "state": "reserved",
                        "on_success": "running",
                        "on_failure": "running",
                        "on_cancel": "running",
                    },
                }
            ]
        },
        actor_id=admin_user.id,
    )
    monkeypatch.setattr(
        "backend.modules.ontology.operations.worker_dispatch.schedule_operation_worker",
        lambda *_args, **_kwargs: None,
    )

    first = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=target,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execute_operation_run(
        db_session,
        run=first,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.commit()
    assert current_state_for_entity(db_session, resource) == "reserved"

    second_target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="taskable_asset",
        canonical_name="Second incident",
    )
    db_session.add(second_target)
    db_session.flush()
    second = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=second_target,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    with pytest.raises(OperationValidationError, match="unavailable"):
        execute_operation_run(
            db_session,
            run=second,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
    db_session.rollback()

    execute_resource_task(db_session, run_id=first.id)
    db_session.commit()
    db_session.refresh(first)
    assert first.status == "succeeded"
    assert current_state_for_entity(db_session, resource) == "running"
    assert (
        first.result["resource_task"]["role_reservation_release"]["resource"][0]["status"]
        == "released"
    )


def _add_reserved_state(session: Session, entity) -> None:
    entity_type = active_entity_type_for_entity(session, entity)
    assert entity_type is not None
    entity_type.operational_config = {
        **dict(entity_type.operational_config or {}),
        "states": [
            *list((entity_type.operational_config or {})["states"]),
            {"name": "reserved", "display_name": "Reserved"},
        ],
    }
    session.add(entity_type)
    session.flush()


def test_role_reservation_releases_when_queued_task_is_cancelled(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    target, resource, _alternative = _entities(db_session, project)
    _add_reserved_state(db_session, resource)
    operation = create_operation_type(
        db_session,
        project=project,
        name="dispatch_cancellable_resource",
        display_name="Dispatch cancellable resource",
        target_entity_type="taskable_asset",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="resource_task",
        adapter_config={
            "roles": [
                {
                    "name": "resource",
                    "entity_refs": [f"entity:{resource.id}"],
                    "required_states": ["running"],
                    "reservation": {
                        "state": "reserved",
                        "on_success": "running",
                        "on_failure": "stuck",
                        "on_cancel": "running",
                    },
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
    monkeypatch.setattr(
        "backend.modules.ontology.operations.worker_dispatch.schedule_operation_worker",
        lambda *_args, **_kwargs: None,
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    run.cancel_requested_at = utcnow()
    db_session.add(run)
    db_session.commit()

    execute_resource_task(db_session, run_id=run.id)
    db_session.commit()
    db_session.refresh(run)
    assert run.status == "cancelled"
    assert current_state_for_entity(db_session, resource) == "running"
    assert run.result["role_reservation_release"]["resource"][0]["status"] == "released"


def test_role_reservation_configuration_requires_every_terminal_state(
    db_session: Session, project: Project, admin_user
) -> None:
    target, resource, _alternative = _entities(db_session, project)
    with pytest.raises(OperationValidationError, match="on_cancel"):
        create_operation_type(
            db_session,
            project=project,
            name="invalid_role_reservation",
            display_name="Invalid role reservation",
            target_entity_type=target.entity_type,
            execution_adapter="resource_task",
            adapter_config={
                "roles": [
                    {
                        "name": "resource",
                        "entity_refs": [f"entity:{resource.id}"],
                        "reservation": {
                            "state": "reserved",
                            "on_success": "running",
                            "on_failure": "running",
                        },
                    }
                ]
            },
            actor_id=admin_user.id,
        )


def test_technical_worker_failure_releases_owned_role_reservation(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    target, resource, _alternative = _entities(db_session, project)
    _add_reserved_state(db_session, resource)
    operation = create_operation_type(
        db_session,
        project=project,
        name="dispatch_worker_failure_resource",
        display_name="Dispatch worker failure resource",
        target_entity_type="taskable_asset",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="resource_task",
        adapter_config={
            "roles": [
                {
                    "name": "resource",
                    "entity_refs": [f"entity:{resource.id}"],
                    "required_states": ["running"],
                    "reservation": {
                        "state": "reserved",
                        "on_success": "running",
                        "on_failure": "stuck",
                        "on_cancel": "running",
                    },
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
    monkeypatch.setattr(
        "backend.modules.ontology.operations.worker_dispatch.schedule_operation_worker",
        lambda *_args, **_kwargs: None,
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execution = OntologyOperationExecution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        operation_run_id=run.id,
        adapter="resource_task",
        status="queued",
        stage="queued",
        attempt_limit=1,
    )
    db_session.add(execution)
    db_session.commit()
    claim = claim_operation_execution(db_session, execution_id=execution.id)
    assert isinstance(claim, Claimed)
    db_session.commit()

    record_execution_failure(
        db_session,
        execution_id=execution.id,
        lease_token=claim.lease_token,
        message="worker process exited",
    )

    db_session.refresh(run)
    assert run.status == "failed"
    assert current_state_for_entity(db_session, resource) == "stuck"
    assert run.result["role_reservation_release"]["resource"][0]["status"] == "released"
