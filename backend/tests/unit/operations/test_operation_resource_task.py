from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution
from backend.models.knowledge.operation_progress import OperationProgress
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    approve_operation_run,
    create_operation_run,
    create_operation_type,
    execute_operation_run,
    update_operation_type,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.execution_worker import (
    claim_operation_execution,
    execute_claimed_operation,
)
from backend.modules.ontology.operations.external_task_protocol import ExternalTaskStatus
from backend.modules.ontology.operations.object_state import (
    ensure_object_state,
    record_state_transition,
)
from backend.modules.ontology.operations.resource_task import execute_resource_task
from backend.modules.ontology.operations.resource_task_external import (
    MAX_TASK_OBSERVATIONS,
    _validate_task_budget,
)
from backend.tests.support.alert_seed_helpers import operational_facility_type


def _entities(session: Session, project: Project) -> tuple[Entity, Entity, Entity]:
    operational_facility_type(session, project, name="taskable_asset")
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="taskable_asset",
        canonical_name="Incident 12",
    )
    available = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="taskable_asset",
        canonical_name="Field Team Alpha",
        properties={"physical_capabilities": ["inspect", "navigate"]},
    )
    unavailable = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="taskable_asset",
        canonical_name="Field Team Bravo",
        properties={"physical_capabilities": ["inspect", "navigate"]},
    )
    session.add_all([target, available, unavailable])
    session.flush()
    unavailable_state = ensure_object_state(session, unavailable)
    record_state_transition(
        session,
        object_state=unavailable_state,
        entity=unavailable,
        to_state="stuck",
        actor_kind="system",
    )
    return target, available, unavailable


def test_resource_task_persists_progress_and_result(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    target, resource, _ = _entities(db_session, project)
    operation = create_operation_type(
        db_session,
        project=project,
        name="dispatch_field_team",
        display_name="Dispatch field team",
        target_entity_type="taskable_asset",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="resource_task",
        adapter_config={
            "roles": [
                {
                    "name": "field_team",
                    "entity_refs": [f"entity:{resource.id}"],
                    "required_states": ["running"],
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
    approve_operation_run(
        db_session,
        run=run,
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
    execute_resource_task(db_session, run_id=run.id)

    db_session.refresh(run)
    progress = db_session.exec(
        select(OperationProgress).where(OperationProgress.operation_id == run.id)
    ).one()
    assert run.status == "succeeded"
    assert run.result["resource_task"]["roles"] == {"field_team": [str(resource.id)]}
    assert progress.stage == "succeeded"
    assert progress.status == "completed"


def test_generic_worker_claim_fences_and_terminalizes_the_operation(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    from backend.core.runtime import Claimed
    from backend.workers import ontology_operations as worker

    target, resource, _ = _entities(db_session, project)
    operation = create_operation_type(
        db_session,
        project=project,
        name="dispatch_with_durable_worker",
        display_name="Dispatch with durable worker",
        target_entity_type="taskable_asset",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="resource_task",
        adapter_config={
            "roles": [
                {
                    "name": "field_team",
                    "entity_refs": [f"entity:{resource.id}"],
                    "required_states": ["running"],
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
        worker.run_ontology_operation_execution,
        "send",
        lambda *_args, **_kwargs: None,
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execution = db_session.exec(
        select(OntologyOperationExecution).where(
            OntologyOperationExecution.operation_run_id == run.id
        )
    ).one()
    claim = claim_operation_execution(db_session, execution_id=execution.id)
    assert isinstance(claim, Claimed)
    db_session.commit()

    execute_claimed_operation(
        db_session,
        execution_id=execution.id,
        lease_token=claim.lease_token,
        lease_check=lambda: None,
        prepare_terminalization=lambda: None,
    )
    db_session.refresh(run)
    db_session.refresh(execution)

    assert run.status == "succeeded"
    assert execution.status == "succeeded"
    assert execution.lease_token is None


def test_resource_task_refuses_unavailable_resource_with_grounded_alternative(
    db_session: Session, project: Project, admin_user
) -> None:
    target, alternative, unavailable = _entities(db_session, project)
    operation = create_operation_type(
        db_session,
        project=project,
        name="dispatch_blocked_team",
        display_name="Dispatch blocked team",
        target_entity_type="taskable_asset",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="resource_task",
        adapter_config={
            "roles": [
                {
                    "name": "field_team",
                    "entity_refs": [f"entity:{unavailable.id}"],
                    "required_states": ["running"],
                    "alternative_entity_refs": [f"entity:{alternative.id}"],
                }
            ],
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

    try:
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
    except OperationValidationError as exc:
        assert "Field Team Bravo" in str(exc)
        assert alternative.canonical_name in str(exc)
    else:
        raise AssertionError("unavailable resource task unexpectedly executed")


@pytest.mark.usefixtures("acting_admin")
def test_resource_task_selector_freezes_capable_available_assignment(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    target, selected, _unavailable = _entities(db_session, project)
    operation = create_operation_type(
        db_session,
        project=project,
        name="dispatch_capable_observer",
        display_name="Dispatch capable observer",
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
                        "count": 1,
                    },
                    "required_states": ["running"],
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
    assert run.result["roles"] == {"observer": [str(selected.id)]}

    later_candidate = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="taskable_asset",
        canonical_name="Aardvark Observer",
        properties={"physical_capabilities": ["inspect", "navigate"]},
    )
    db_session.add(later_candidate)
    db_session.flush()
    execute_resource_task(db_session, run_id=run.id)

    db_session.refresh(run)
    result = run.result["resource_task"]
    assert run.status == "succeeded"
    assert result["roles"] == {"observer": [str(selected.id)]}
    audit = result["role_selections"]["observer"]
    assert audit["frozen"] is True
    assert audit["selected_entity_ids"] == [str(selected.id)]
    assert str(later_candidate.id) in audit["eligible_entity_ids"]
    rejected = {row["entity_id"]: row["reasons"] for row in audit["rejected"]}
    assert rejected[str(target.id)] == [
        {"kind": "missing_capabilities", "values": ["inspect", "navigate"]}
    ]


@pytest.mark.parametrize(
    ("selector", "message"),
    [
        ({"entity_types": ["taskable_asset"]}, "capability_property"),
        (
            {
                "entity_types": ["taskable_asset"],
                "capability_property": "physical_capabilities",
                "required_capabilities": [],
            },
            "required_capabilities",
        ),
        (
            {
                "entity_types": ["taskable_asset"],
                "capability_property": "physical_capabilities",
                "required_capabilities": ["inspect"],
                "count": 0,
            },
            "count",
        ),
    ],
)
def test_resource_task_rejects_invalid_role_selector(
    db_session: Session,
    project: Project,
    admin_user,
    selector: dict,
    message: str,
) -> None:
    operational_facility_type(db_session, project, name="taskable_asset")
    with pytest.raises(OperationValidationError, match=message):
        create_operation_type(
            db_session,
            project=project,
            name=f"invalid_selector_{uuid.uuid4().hex}",
            display_name="Invalid selector",
            target_entity_type="taskable_asset",
            execution_adapter="resource_task",
            adapter_config={"roles": [{"name": "observer", "selector": selector}]},
            actor_id=admin_user.id,
        )


def test_resource_task_rejects_unknown_driver_and_incomplete_spatial_roles(
    db_session: Session, project: Project, admin_user
) -> None:
    _target, resource, _unavailable = _entities(db_session, project)
    for name, adapter_config, message in (
        (
            "dispatch_unknown_driver",
            {
                "roles": [{"name": "resource", "entity_refs": [f"entity:{resource.id}"]}],
                "driver": "untrusted_driver",
            },
            "unsupported resource_task driver",
        ),
        (
            "dispatch_incomplete_spatial_roles",
            {
                "roles": [{"name": "resource", "entity_refs": [f"entity:{resource.id}"]}],
                "driver": "spatial_simulation",
                "site_model_id": str(uuid.uuid4()),
                "resource_role": "resource",
                "item_role": "item",
            },
            "spatial_simulation requires destination_role",
        ),
        (
            "dispatch_unknown_failure_state",
            {
                "roles": [{"name": "resource", "entity_refs": [f"entity:{resource.id}"]}],
                "target_failed_state": "teleported",
            },
            "target_failed_state must reference a declared operational state",
        ),
        (
            "dispatch_invalid_external_endpoint",
            {
                "roles": [
                    {"name": "manipulator", "entity_refs": ["target"]},
                    {"name": "payload", "entity_refs": ["linked:assigned_item"]},
                    {"name": "dropoff", "entity_refs": ["linked:delivery_destination"]},
                ],
                "driver": "external_task",
                "endpoint_id": "../../endpoint",
                "task_type": "test.pose-transfer.v1",
                "site_model_id": "00000000-0000-4000-8000-000000000001",
            },
            "requires a valid endpoint_id",
        ),
    ):
        try:
            create_operation_type(
                db_session,
                project=project,
                name=name,
                display_name=name.replace("_", " ").title(),
                target_entity_type="taskable_asset",
                approval_policy={"requires_approval": False, "allow_auto_execute": True},
                execution_adapter="resource_task",
                adapter_config=adapter_config,
                actor_id=admin_user.id,
            )
        except OperationValidationError as exc:
            assert message in str(exc)
        else:
            raise AssertionError(f"invalid resource task {name} unexpectedly validated")


def test_resource_task_metadata_update_preserves_adapter_configuration(
    db_session: Session, project: Project, admin_user
) -> None:
    _target, resource, _unavailable = _entities(db_session, project)
    config = {"roles": [{"name": "resource", "entity_refs": [f"entity:{resource.id}"]}]}
    operation = create_operation_type(
        db_session,
        project=project,
        name="dispatch_preserved_config",
        display_name="Dispatch preserved config",
        target_entity_type="taskable_asset",
        execution_adapter="resource_task",
        adapter_config=config,
        actor_id=admin_user.id,
    )

    update_operation_type(
        db_session,
        operation_type=operation,
        project=project,
        display_name="Renamed dispatch",
    )

    assert operation.adapter_config == config


@pytest.mark.parametrize(
    ("observation_count", "now", "deadline", "message"),
    [
        (0, 10.0, 10.0, "exceeded 5 seconds"),
        (MAX_TASK_OBSERVATIONS, 9.0, 10.0, "exceeded 10000 observations"),
    ],
)
def test_external_task_budget_is_bounded_across_streamed_pages(
    observation_count: int,
    now: float,
    deadline: float,
    message: str,
) -> None:
    status = ExternalTaskStatus.model_validate(
        {
            "protocol_version": "lodge.external-task.v1",
            "task_id": "task-1",
            "status": "running",
            "cursor": 1,
            "has_more": True,
            "observations": [
                {
                    "entity_id": str(uuid.uuid4()),
                    "frame_entity_id": str(uuid.uuid4()),
                    "position_m": [0, 0, 0],
                    "observed_at": "2026-08-22T12:00:00Z",
                }
            ],
        }
    )

    with pytest.raises(OperationValidationError, match=message):
        _validate_task_budget(
            status=status,
            observation_count=observation_count,
            now=now,
            deadline=deadline,
            timeout=5,
        )
