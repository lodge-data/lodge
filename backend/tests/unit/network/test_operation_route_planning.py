from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyObjectState
from backend.models.knowledge.operation_progress import OperationProgress
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    approve_operation_run,
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.route_planning import execute_route_planning
from backend.modules.ontology.route_planning import RoutePlan
from backend.tests.support.alert_seed_helpers import operational_facility_type


@pytest.mark.usefixtures("acting_admin")
def test_route_planning_operation_persists_governed_assignments(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    operational_facility_type(db_session, project, name="route_asset")
    shift_start = datetime(2026, 8, 13, 13, tzinfo=timezone.utc)
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="route_asset",
        canonical_name="Friday recovery plan",
    )
    vehicle = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="route_asset",
        canonical_name="Service vehicle",
        properties={
            "latitude": 43.0,
            "longitude": -88.0,
            "route_capacity": 20,
            "shift_start": shift_start.isoformat(),
            "shift_end": (shift_start + timedelta(hours=8)).isoformat(),
            "territory": "north",
            "skills": ["alcohol_delivery"],
        },
    )
    account = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="route_asset",
        canonical_name="Account 42",
        properties={
            "latitude": 43.1,
            "longitude": -88.1,
            "route_demand": 4,
            "route_priority": 10,
            "territory": "north",
            "required_skills": ["alcohol_delivery"],
        },
    )
    db_session.add_all([target, vehicle, account])
    db_session.flush()
    operation = create_operation_type(
        db_session,
        project=project,
        name="plan_recovery_route",
        display_name="Plan recovery route",
        target_entity_type="route_asset",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="route_planning",
        adapter_config={
            "profile": "delivery",
            "resource_entity_ids": [str(vehicle.id)],
            "stop_entity_ids": [str(account.id)],
            "resource_resulting_state": "stuck",
            "stop_resulting_state": "running",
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
    plan = RoutePlan(
        profile="delivery",
        objective="priority_then_drive_time",
        algorithm="test",
        provider="test roads",
        generated_at=shift_start.isoformat(),
        inputs={
            "resources": [{"id": str(vehicle.id)}],
            "stops": [{"id": str(account.id)}],
        },
        routes=(
            {
                "resource": {"id": str(vehicle.id), "name": vehicle.canonical_name},
                "stops": [{"id": str(account.id), "name": account.canonical_name}],
                "geometry": {
                    "type": "LineString",
                    "coordinates": [[-88.0, 43.0], [-88.1, 43.1]],
                },
            },
        ),
        unassigned=(),
        assumptions=("Plans are proposed assignments, not observed telemetry.",),
    )
    supplied_provider = object()
    captured: dict[str, object] = {}

    def _plan_routes(*_args, **kwargs):
        captured.update(kwargs)
        return plan

    monkeypatch.setattr(
        "backend.modules.ontology.operations.route_planning.plan_routes",
        _plan_routes,
    )

    execute_route_planning(db_session, run_id=run.id, provider=supplied_provider)

    db_session.refresh(run)
    db_session.refresh(target)
    db_session.refresh(vehicle)
    progress = db_session.exec(
        select(OperationProgress).where(OperationProgress.operation_id == run.id)
    ).one()
    assert run.status == "succeeded"
    assert target.properties["route_plan"]["provider"] == "test roads"
    assert vehicle.properties["planned_route_status"] == "approved"
    assert vehicle.properties["planned_route"]["resource"]["id"] == str(vehicle.id)
    assert vehicle.properties["planned_route"]["stop_resulting_state"] == "running"
    vehicle_state = db_session.exec(
        select(OntologyObjectState).where(OntologyObjectState.entity_id == vehicle.id)
    ).one()
    assert vehicle_state.previous_state == "running"
    assert vehicle_state.state == "stuck"
    assert vehicle_state.updated_by_operation_run_id == run.id
    assert captured["provider"] is supplied_provider
    assert progress.stage == "succeeded"
    assert progress.status == "completed"


def test_route_planning_worker_rejects_target_outside_recorded_run_scope(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    operational_facility_type(db_session, project, name="route_asset")
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="route_asset",
        canonical_name="Scoped route plan",
    )
    vehicle = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="route_asset",
        canonical_name="Service vehicle",
        properties={"latitude": 43.0, "longitude": -88.0},
    )
    stop = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="route_asset",
        canonical_name="Account 42",
        properties={"latitude": 43.1, "longitude": -88.1},
    )
    db_session.add_all([target, vehicle, stop])
    db_session.flush()
    operation = create_operation_type(
        db_session,
        project=project,
        name="plan_scoped_route",
        display_name="Plan scoped route",
        target_entity_type="route_asset",
        approval_policy={"requires_approval": False},
        execution_adapter="route_planning",
        adapter_config={
            "resource_entity_ids": [str(vehicle.id)],
            "stop_entity_ids": [str(stop.id)],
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
    approve_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    foreign_project = Project(
        tenant_id=project.tenant_id,
        owner_id=admin_user.id,
        name="Foreign project",
        description="Cross-project scope fixture",
    )
    db_session.add(foreign_project)
    db_session.flush()
    foreign_target = Entity(
        tenant_id=project.tenant_id,
        project_id=foreign_project.id,
        entity_type="route_asset",
        canonical_name="Foreign route plan",
    )
    db_session.add(foreign_target)
    db_session.flush()
    run.target_entity_id = foreign_target.id
    db_session.add(run)
    db_session.flush()

    execute_route_planning(db_session, run_id=run.id, provider=object())

    db_session.refresh(run)
    assert run.status == "failed"
    assert "unavailable in this project" in (run.error or "")
