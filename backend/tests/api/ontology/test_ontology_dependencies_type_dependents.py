"""Dependency reads can list other projects that use the requested project's types."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.tests.api.ontology.test_ontology_dependencies import body, graph
from backend.tests.support.cross_project_world import add_project, add_type

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_type_dependents_list_other_projects_that_use_a_reached_type(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    nodes, _ = graph(db_session, project)
    linking = add_project(db_session, project.owner_id, "Bill of materials")
    declared = add_type(
        db_session,
        linking,
        name="uses_part",
        to_project=project,
        from_type="order",
        to_type="part",
    )
    db_session.commit()
    request = body(nodes[0])

    plain = admin_client.post(f"/api/ontology/dependencies?project_id={project.id}", json=request)
    assert plain.status_code == 200, plain.text
    assert plain.json()["type_dependents"] == []

    request["include_type_dependents"] = True
    response = admin_client.post(
        f"/api/ontology/dependencies?project_id={project.id}", json=request
    )
    assert response.status_code == 200, response.text
    assert response.json()["type_dependents"] == [
        {
            "entity_type": "part",
            "kind": "relationship_type",
            "project_id": str(linking.id),
            "project_name": "Bill of materials",
            "id": str(declared.id),
            "name": "uses_part",
        }
    ]
