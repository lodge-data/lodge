"""Project pins used by the App Workspace data bridge cannot be overridden."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.projects.members import ProjectMember
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.permissions.role_lookup import role_id_for_key
from backend.tests.api.apps.asset_lineage_helpers import seed_document
from backend.tests.support.guest_access import define_dimension, restrict_entity

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_app_read_project_pin_hides_foreign_assets(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Pinned entity",
        properties={},
    )
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Pinned table",
        pg_table_name=f"dt_{uuid.uuid4().hex[:8]}",
        columns=[{"name": "id", "type": "TEXT"}],
    )
    document = seed_document(db_session, project, "pinned.txt")
    db_session.add_all([entity, table])
    db_session.commit()

    foreign_project = uuid.uuid4()
    requests = [
        f"/api/ontology/entities/{entity.id}/timeseries?project_id={foreign_project}",
        f"/api/ontology/entities/{entity.id}/lifecycle?project_id={foreign_project}",
        f"/api/assets/document/{document.id}/lineage?project_id={foreign_project}",
        f"/api/assets/document/{document.id}/citations?project_id={foreign_project}",
        f"/api/assets/document/{document.id}/upstream-evidence?project_id={foreign_project}",
        f"/api/tables/{table.id}/preview?project_id={foreign_project}",
    ]

    for path in requests:
        response = admin_client.get(path)
        assert response.status_code == 404, (path, response.text)


def test_app_read_project_pin_allows_its_own_assets(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Visible entity",
        properties={},
    )
    document = seed_document(db_session, project, "visible.txt")
    db_session.add(entity)
    db_session.commit()

    timeline = admin_client.get(
        f"/api/ontology/entities/{entity.id}/timeseries",
        params={"project_id": str(project.id)},
    )
    lifecycle = admin_client.get(
        f"/api/ontology/entities/{entity.id}/lifecycle",
        params={"project_id": str(project.id)},
    )
    lineage = admin_client.get(
        f"/api/assets/document/{document.id}/lineage",
        params={"project_id": str(project.id)},
    )

    assert timeline.status_code == 200, timeline.text
    assert timeline.json() == []
    assert lifecycle.status_code == 200, lifecycle.text
    assert lineage.status_code == 200, lineage.text
    assert lineage.json()["origin"]["id"] == str(document.id)


def test_entity_lifecycle_hides_object_policy_restricted_entity(
    user_client: TestClient,
    db_session: Session,
    project: Project,
    normal_user: User,
) -> None:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Restricted entity",
        properties={},
    )
    db_session.add_all(
        [
            entity,
            ProjectMember(
                project_id=project.id,
                user_id=normal_user.id,
                role_id=role_id_for_key(db_session, key="viewer", tenant_id=None),
            ),
        ]
    )
    db_session.commit()
    entity_id = entity.id
    url = f"/api/ontology/entities/{entity_id}/lifecycle"
    params = {"project_id": str(project.id)}
    # The viewer reads the record until it is restricted to a scope they lack.
    assert user_client.get(url, params=params).status_code == 200
    restrict_entity(
        db_session, define_dimension(db_session, project, "team", ["staff"]), entity_id, "staff"
    )
    db_session.commit()

    response = user_client.get(url, params=params)

    # Exactly the answer an id that never existed gets.
    missing = user_client.get(f"/api/ontology/entities/{uuid.uuid4()}/lifecycle", params=params)
    assert response.status_code == missing.status_code == 404
    assert response.json() == missing.json()
