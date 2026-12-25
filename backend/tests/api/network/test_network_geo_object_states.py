"""Live map state identifies objects that can accept an operation now."""

from __future__ import annotations

from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyObjectState
from backend.models.projects.projects import Project
from backend.tests.support.alert_seed_helpers import operation_type, operational_facility_type
from backend.tests.support.geo_seed_helpers import facility_entity


def _request(client: TestClient, project: Project, *entity_ids: object):
    return client.post(
        "/api/network/geo/object-states",
        json={
            "project_id": str(project.id),
            "entity_ids": [str(entity_id) for entity_id in entity_ids],
        },
    )


def test_actionable_entities_follow_the_runtime_state_gate(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    operational_facility_type(db_session, project)
    entity = facility_entity(db_session, project, "Line 4")
    operation_type(
        db_session,
        project,
        allowed_source_states=["stuck"],
        resulting_state="running",
    )
    db_session.commit()

    before = _request(admin_client, project, entity.id)
    assert before.status_code == 200, before.text
    assert before.json()["actionable_entity_ids"] == []

    db_session.add(
        OntologyObjectState(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type=entity.entity_type,
            state="stuck",
        )
    )
    db_session.commit()

    after = _request(admin_client, project, entity.id)
    assert after.status_code == 200, after.text
    assert after.json()["actionable_entity_ids"] == [str(entity.id)]


def test_unrestricted_operation_is_available_from_the_implicit_initial_state(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    operational_facility_type(db_session, project)
    entity = facility_entity(db_session, project, "Line 5")
    operation_type(db_session, project, allowed_source_states=[])
    db_session.commit()

    response = _request(admin_client, project, entity.id)

    assert response.status_code == 200, response.text
    assert response.json()["actionable_entity_ids"] == [str(entity.id)]


def test_world_record_is_actionable_only_through_a_stateless_action(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="vendor",
            display_name="Vendor",
            stratum="world",
        )
    )
    vendor = facility_entity(db_session, project, "Acme Castings", entity_type="vendor")
    # Saved before world targets refused states: discovery must not offer it.
    operation_type(
        db_session,
        project,
        name="close_vendor",
        target_entity_type="vendor",
        resulting_state="closed",
    )
    db_session.commit()

    before = _request(admin_client, project, vendor.id)
    assert before.status_code == 200, before.text
    assert before.json()["actionable_entity_ids"] == []

    operation_type(db_session, project, name="hold_vendor", target_entity_type="vendor")
    db_session.commit()

    after = _request(admin_client, project, vendor.id)
    assert after.status_code == 200, after.text
    assert after.json()["actionable_entity_ids"] == [str(vendor.id)]


def test_operational_action_host_can_attach_to_visible_world_entity(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    operational_facility_type(db_session, project)
    host = facility_entity(db_session, project, "Opening plan")
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="account",
            display_name="Account",
            stratum="world",
        )
    )
    anchor = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="account",
        canonical_name="Harbor Market",
        properties={},
    )
    db_session.add(anchor)
    db_session.flush()
    operation = operation_type(db_session, project, allowed_source_states=[])
    operation.adapter_config = {
        "map_anchor_entity_id": str(anchor.id),
        "plan_entity_id": str(host.id),
    }
    db_session.add(operation)
    db_session.commit()

    response = _request(admin_client, project, anchor.id)

    assert response.status_code == 200, response.text
    assert response.json()["actionable_entity_ids"] == [str(anchor.id)]
    assert response.json()["action_target_entity_ids"] == {str(anchor.id): str(host.id)}


def test_actions_only_skips_entity_hydration_without_active_operations(
    admin_client,
    db_session,
    project,
    monkeypatch,
):
    from backend.api.network import geo_object_states as geo

    entity = facility_entity(db_session, project, "No operations")
    db_session.commit()

    def unexpected_state_query():
        raise AssertionError("No actions can exist: state hydration is unnecessary")

    monkeypatch.setattr(geo, "_state_rows_sql", unexpected_state_query)
    response = admin_client.post(
        "/api/network/geo/object-states?actions_only=true",
        json={"project_id": str(project.id), "entity_ids": [str(entity.id)]},
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "actionable_entity_ids": [],
        "action_target_entity_ids": {},
        "project_actions_unavailable": True,
    }


def test_actions_only_preserves_active_operation_targets(admin_client, db_session, project):
    operational_facility_type(db_session, project)
    entity = facility_entity(db_session, project, "Action target")
    operation_type(db_session, project, allowed_source_states=[])
    db_session.commit()
    complete = _request(admin_client, project, entity.id)
    response = admin_client.post(
        "/api/network/geo/object-states?actions_only=true",
        json={"project_id": str(project.id), "entity_ids": [str(entity.id)]},
    )
    assert complete.status_code == response.status_code == 200
    assert response.json() == {
        key: complete.json()[key]
        for key in ("actionable_entity_ids", "action_target_entity_ids", "withheld_entity_ids")
    }
    assert response.json()["actionable_entity_ids"] == [str(entity.id)]


def test_actions_only_does_not_read_operations_without_capabilities(
    admin_client,
    db_session,
    project,
    monkeypatch,
):
    from dataclasses import replace

    from backend.api.network import geo_object_states as geo

    operational_facility_type(db_session, project)
    entity = facility_entity(db_session, project, "Restricted caller")
    operation_type(db_session, project, allowed_source_states=[])
    db_session.commit()
    verify = geo.verify_project_capability

    def restricted(*args, **kwargs):
        return replace(verify(*args, **kwargs), capabilities=frozenset({"ontology.data.read"}))

    def unexpected_state_query():
        raise AssertionError("Caller cannot see operations")

    monkeypatch.setattr(geo, "verify_project_capability", restricted)
    monkeypatch.setattr(geo, "_state_rows_sql", unexpected_state_query)
    response = admin_client.post(
        "/api/network/geo/object-states?actions_only=true",
        json={"project_id": str(project.id), "entity_ids": [str(entity.id)]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["project_actions_unavailable"] is True


def test_actions_only_ignores_operation_definitions_on_another_branch(
    admin_client,
    db_session,
    project,
):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.models.project_branches import ProjectBranch

    operational_facility_type(db_session, project)
    entity = facility_entity(db_session, project, "Main target")
    branch = ProjectBranch(
        tenant_id=project.tenant_id, project_id=project.id, name="Operations branch"
    )
    db_session.add(branch)
    db_session.flush()
    with selected_branch_scope(branch.id):
        operation_type(db_session, project, allowed_source_states=[])
    db_session.commit()
    body = {"project_id": str(project.id), "entity_ids": [str(entity.id)]}
    main = admin_client.post("/api/network/geo/object-states?actions_only=true", json=body)
    assert main.status_code == 200, main.text
    assert main.json()["project_actions_unavailable"] is True
    selected = admin_client.post(
        "/api/network/geo/object-states?actions_only=true",
        json=body,
        headers={"X-Lodge-Branch-Id": str(branch.id)},
    )
    assert selected.status_code == 200, selected.text
    assert selected.json().get("project_actions_unavailable") is not True
    assert selected.json()["actionable_entity_ids"] == [str(entity.id)]


def test_actions_only_still_checks_project_access(admin_client, project):
    import uuid

    response = admin_client.post(
        "/api/network/geo/object-states?actions_only=true",
        json={"project_id": str(uuid.uuid4()), "entity_ids": [str(uuid.uuid4())]},
    )
    assert response.status_code == 404
