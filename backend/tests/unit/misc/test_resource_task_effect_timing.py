from __future__ import annotations

from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations import resource_task as resource_task_module
from backend.modules.ontology.operations.resource_task import execute_resource_task
from backend.tests.support.alert_seed_helpers import operational_facility_type


def _resource_effect_run(session: Session, project: Project, actor_id, monkeypatch):
    operational_facility_type(session, project, name="taskable_asset")
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="taskable_asset",
        canonical_name="Physical task",
        properties={},
    )
    resource = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="taskable_asset",
        canonical_name="Assigned resource",
        properties={},
    )
    session.add_all([target, resource])
    session.flush()
    operation = create_operation_type(
        session,
        project=project,
        name="worker_effect_timing",
        display_name="Worker effect timing",
        target_entity_type="taskable_asset",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="resource_task",
        adapter_config={
            "roles": [{"name": "resource", "entity_refs": [f"entity:{resource.id}"]}]
        },
        effect_schema={
            "version": 1,
            "effects": [
                {
                    "kind": "update_target_properties",
                    "properties": {"physical_result": "complete"},
                }
            ],
        },
        actor_id=actor_id,
    )
    run = create_operation_run(
        session,
        operation_type=operation,
        target_entity=target,
        actor_id=actor_id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    monkeypatch.setattr(
        "backend.modules.ontology.operations.worker_dispatch.schedule_operation_worker",
        lambda *_args, **_kwargs: None,
    )
    execute_operation_run(
        session,
        run=run,
        actor_id=actor_id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    session.commit()
    session.refresh(target)
    session.refresh(run)
    return target, run


def test_resource_task_effect_waits_for_worker_success(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    target, run = _resource_effect_run(
        db_session, project, admin_user.id, monkeypatch
    )

    assert target.properties == {}
    assert run.result["graph_effects"] == {"applied": [], "deferred": True}

    execute_resource_task(db_session, run_id=run.id)
    db_session.commit()
    db_session.refresh(target)
    db_session.refresh(run)

    assert run.status == "succeeded"
    assert target.properties["physical_result"] == "complete"
    assert run.result["graph_effects"]["applied"][0]["kind"] == "update_target_properties"


def test_resource_task_failure_rolls_back_deferred_effect(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    target, run = _resource_effect_run(
        db_session, project, admin_user.id, monkeypatch
    )
    original_release = resource_task_module.release_resource_role_reservations

    def fail_success_release(*args, outcome: str, **kwargs):
        if outcome == "succeeded":
            raise RuntimeError("simulated terminal failure")
        return original_release(*args, outcome=outcome, **kwargs)

    monkeypatch.setattr(
        "backend.modules.ontology.operations.resource_task.release_resource_role_reservations",
        fail_success_release,
    )

    execute_resource_task(db_session, run_id=run.id)
    db_session.commit()
    db_session.refresh(target)
    db_session.refresh(run)

    assert run.status == "failed"
    assert target.properties == {}
    assert run.result["graph_effects"] == {"applied": [], "deferred": True}
