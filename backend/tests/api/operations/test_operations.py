"""``project_id`` scoping on the operation routes that lacked it.

``post_operation_run`` derives its project from the operation type in the
body, and the run mutations from the run id, and both then authorize against
the caller's capabilities in *that* project. For a caller bounded to one
project -- an App Workspace app, an integration keyed to a project -- that
meant naming a foreign id was enough to act outside its bounds, using
whatever access the operator behind it happened to hold.

These routes now accept the same optional ``project_id`` their PATCH siblings
always did, and refuse anything outside it. Optional, because existing
callers that never pass it keep their previous behavior.
"""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.projects.projects import Project

pytestmark = pytest.mark.integration


def _seed_entity(session: Session, project: Project, name: str = "Grace Church") -> Entity:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="church",
            display_name="Church",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "new",
                "states": [{"name": "new", "display_name": "New"}],
            },
        )
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="church",
        canonical_name=name,
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def _other_project(session: Session, project: Project, owner_id) -> Project:
    other = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other",
        owner_id=owner_id,
    )
    session.add(other)
    session.commit()
    return other


def _operation_type(client: TestClient, project: Project, name: str) -> str:
    response = client.post(
        "/api/ontology/operation-types",
        json={
            "project_id": str(project.id),
            "name": name,
            "display_name": name.replace("_", " ").title(),
            "target_entity_type": "church",
            "execution_adapter": "noop",
        },
    )
    assert response.status_code == 201, response.text
    return str(response.json()["id"])


def test_create_run_refuses_an_operation_type_outside_the_named_project(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    _seed_entity(db_session, project)
    other = _other_project(db_session, project, admin_user.id)
    other_entity = _seed_entity(db_session, other, name="Other Church")
    foreign_type = _operation_type(admin_client, other, "draft_email")

    # The operator can propose in both projects, so without the scope this
    # would succeed. Naming the caller's own project is what refuses it.
    scoped = admin_client.post(
        f"/api/ontology/operation-runs?project_id={project.id}",
        json={
            "operation_type_id": foreign_type,
            "target_entity_id": str(other_entity.id),
        },
    )
    assert scoped.status_code == 404, scoped.text


def test_create_run_still_works_when_the_project_matches(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entity = _seed_entity(db_session, project)
    operation_type = _operation_type(admin_client, project, "draft_email")

    response = admin_client.post(
        f"/api/ontology/operation-runs?project_id={project.id}",
        json={
            "operation_type_id": operation_type,
            "target_entity_id": str(entity.id),
        },
    )
    assert response.status_code == 201, response.text


def test_create_run_without_project_id_keeps_its_previous_behavior(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entity = _seed_entity(db_session, project)
    operation_type = _operation_type(admin_client, project, "draft_email")

    response = admin_client.post(
        "/api/ontology/operation-runs",
        json={
            "operation_type_id": operation_type,
            "target_entity_id": str(entity.id),
        },
    )
    assert response.status_code == 201, response.text


def test_execute_refuses_a_run_outside_the_named_project(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    other = _other_project(db_session, project, admin_user.id)
    other_entity = _seed_entity(db_session, other, name="Other Church")
    foreign_type = _operation_type(admin_client, other, "draft_email")
    created = admin_client.post(
        "/api/ontology/operation-runs",
        json={
            "operation_type_id": foreign_type,
            "target_entity_id": str(other_entity.id),
        },
    )
    assert created.status_code == 201, created.text
    run_id = created.json()["id"]

    # The execute route carries no project of its own, so this is the only
    # thing standing between an app and any run its operator can execute.
    refused = admin_client.post(
        f"/api/ontology/operation-runs/{run_id}/execute?project_id={project.id}",
    )
    assert refused.status_code == 404, refused.text


def test_entity_operations_refuses_an_entity_outside_the_named_project(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    _seed_entity(db_session, project)
    other = _other_project(db_session, project, admin_user.id)
    other_entity = _seed_entity(db_session, other, name="Other Church")

    refused = admin_client.get(
        f"/api/ontology/entities/{other_entity.id}/operations?project_id={project.id}",
    )
    assert refused.status_code == 404, refused.text

    allowed = admin_client.get(
        f"/api/ontology/entities/{other_entity.id}/operations?project_id={other.id}",
    )
    assert allowed.status_code == 200, allowed.text
