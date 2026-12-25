"""Bounded relationship windows for entity detail routes."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope as branch_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.project_branches import ProjectBranch
from backend.models.projects.projects import Project

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_ontology_entity_detail_relationships_are_windowed(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    source = _add_entity_with_relationships(db_session, project, relationship_count=3)

    response = admin_client.get(f"/api/ontology/entities/{source.id}?relationship_limit=2")
    assert response.status_code == 200, response.text
    body = response.json()

    assert len(body["relationships"]) == 2
    assert body["relationships_window"] == {
        "limit": 2,
        "returned": 2,
        "has_more": True,
        "total": 3,
    }


def test_network_entity_detail_relationships_are_windowed(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    source = _add_entity_with_relationships(db_session, project, relationship_count=3)

    response = admin_client.get(
        f"/api/network/entity/{source.id}?project_id={project.id}&relationship_limit=2"
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert len(body["relationships"]) == 2
    assert body["relationships_window"] == {
        "limit": 2,
        "returned": 2,
        "has_more": True,
        "total": 3,
    }
    assert body["metrics"]["source"] == "network_graph_projection"


def test_network_entity_summary_skips_the_parts_that_read_every_edge(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The summary card's read: the entity's own fields, no window, no gated degree.

    Both left-out parts read every edge of the entity. The test fails if either
    is still computed, not merely if it is left out of the response.
    """
    import backend.api.network.entities as routes

    source = _add_entity_with_relationships(db_session, project, relationship_count=3)

    def _must_not_run(*_args, **_kwargs):
        raise AssertionError("a summary read computed a section it was asked to leave out")

    monkeypatch.setattr(routes, "relationship_read_model_window_for_entity", _must_not_run)
    monkeypatch.setattr(routes, "projected_entity_metrics", _must_not_run)
    monkeypatch.setattr(routes, "_projection_status", _must_not_run)
    monkeypatch.setattr(routes, "_network_projection_meta", _must_not_run)

    response = admin_client.get(
        f"/api/network/entity/{source.id}?project_id={project.id}&relationship_limit=4"
        "&include_relationships=false&include_metrics=false"
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["canonical_name"] == "Ada"
    assert body["mention_count"] == 3
    assert body["relationships"] == []
    assert body["relationships_window"] is None
    assert body["graph_projection"] is None
    assert body["metrics"] == {"status": "omitted", "source": "network_graph_projection"}


def test_entity_detail_relationship_window_reports_complete_page(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    source = _add_entity_with_relationships(db_session, project, relationship_count=2)

    response = admin_client.get(f"/api/ontology/entities/{source.id}?relationship_limit=3")
    assert response.status_code == 200, response.text
    body = response.json()

    assert len(body["relationships"]) == 2
    assert body["relationships_window"] == {
        "limit": 3,
        "returned": 2,
        "has_more": False,
        "total": 2,
    }


def test_project_relationships_are_paged_and_filterable(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _add_entity_with_relationships(db_session, project, relationship_count=3)

    first = admin_client.get(
        "/api/ontology/relationships",
        params={
            "project_id": str(project.id),
            "relationship_type": "works_at",
            "limit": 2,
        },
    )
    assert first.status_code == 200, first.text
    first_rows = first.json()
    assert len(first_rows) == 2
    assert {row["relationship_type"] for row in first_rows} == {"works_at"}
    assert all(row["from_entity_id"] and row["to_entity_id"] for row in first_rows)

    second = admin_client.get(
        "/api/ontology/relationships",
        params={
            "project_id": str(project.id),
            "relationship_type": "works_at",
            "limit": 2,
            "offset": 2,
        },
    )
    assert second.status_code == 200, second.text
    second_rows = second.json()
    assert len(second_rows) == 1
    assert {row["id"] for row in first_rows}.isdisjoint({row["id"] for row in second_rows})

    absent = admin_client.get(
        "/api/ontology/relationships",
        params={
            "project_id": str(project.id),
            "relationship_type": "does_not_exist",
        },
    )
    assert absent.status_code == 200, absent.text
    assert absent.json() == []


def test_project_relationships_follow_selected_branch_scope(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _add_entity_with_relationships(db_session, project, relationship_count=1)
    branch = ProjectBranch(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Relationship isolation",
    )
    db_session.add(branch)
    db_session.flush()
    with branch_scope(branch.id):
        source = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type="message_decision_packet",
            canonical_name="Branch packet",
        )
        target = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            entity_type="person",
            canonical_name="Branch person",
        )
        db_session.add_all([source, target])
        db_session.flush()
        branch_relationship = EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            project_branch_id=branch.id,
            from_entity_id=source.id,
            to_entity_id=target.id,
            relationship_type="packet_for_person",
        )
        db_session.add(branch_relationship)
        branch_relationship_id = branch_relationship.id
        db_session.commit()

    main = admin_client.get(
        "/api/ontology/relationships",
        params={"project_id": str(project.id)},
    )
    assert main.status_code == 200, main.text
    assert str(branch_relationship_id) not in {row["id"] for row in main.json()}

    selected = admin_client.get(
        "/api/ontology/relationships",
        params={"project_id": str(project.id)},
        headers={"X-Lodge-Branch-Id": str(branch.id)},
    )
    assert selected.status_code == 200, selected.text
    assert str(branch_relationship_id) in {row["id"] for row in selected.json()}


def test_entity_relationship_window_filters_by_valid_year(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada",
    )
    old_team = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Old Lab",
    )
    current_team = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Current Lab",
    )
    db_session.add_all([source, old_team, current_team])
    db_session.flush()
    db_session.add_all(
        [
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=source.id,
                to_entity_id=old_team.id,
                relationship_type="works_at",
                valid_from=datetime(2020, 1, 1, tzinfo=UTC),
                valid_to=datetime(2022, 12, 31, tzinfo=UTC),
            ),
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=source.id,
                to_entity_id=current_team.id,
                relationship_type="works_at",
                valid_from=datetime(2023, 1, 1, tzinfo=UTC),
                valid_to=datetime(2026, 12, 31, tzinfo=UTC),
            ),
        ]
    )
    db_session.commit()

    response = admin_client.get(
        f"/api/ontology/entities/{source.id}/relationships",
        params={"valid_at": "2024-07-01T00:00:00Z"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["valid_at"].startswith("2024-07-01T00:00:00")
    assert [row["entity_name"] for row in body["relationships"]] == ["Current Lab"]
    assert body["relationships_window"] == {
        "limit": 250,
        "returned": 1,
        "has_more": False,
        "total": 1,
    }


def test_entity_relationship_window_rejects_invalid_time_ranges(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    source = _add_entity_with_relationships(db_session, project, relationship_count=1)
    path = f"/api/ontology/entities/{source.id}/relationships"

    combined = admin_client.get(
        path,
        params={
            "valid_at": "2024-01-01T00:00:00Z",
            "valid_from": "2024-01-01T00:00:00Z",
            "valid_to": "2024-12-31T00:00:00Z",
        },
    )
    partial = admin_client.get(path, params={"valid_from": "2024-01-01T00:00:00Z"})
    reversed_range = admin_client.get(
        path,
        params={
            "valid_from": "2025-01-01T00:00:00Z",
            "valid_to": "2024-01-01T00:00:00Z",
        },
    )

    assert combined.status_code == 422
    assert partial.status_code == 422
    assert reversed_range.status_code == 422


def test_relationship_batch_rejects_partial_time_range(
    admin_client: TestClient,
    project: Project,
) -> None:
    response = admin_client.post(
        "/api/ontology/entities/relationships/batch",
        params={"project_id": str(project.id)},
        json={"entity_ids": [str(project.id)], "valid_from": "2024-01-01T00:00:00Z"},
    )

    assert response.status_code == 422


def test_entity_relationship_window_pages_and_filters_by_type(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    source = _add_entity_with_relationships(db_session, project, relationship_count=3)

    first = admin_client.get(
        f"/api/ontology/entities/{source.id}/relationships",
        params={
            "project_id": str(project.id),
            "relationship_type": "works_at",
            "limit": 1,
        },
    )
    second = admin_client.get(
        f"/api/ontology/entities/{source.id}/relationships",
        params={
            "project_id": str(project.id),
            "relationship_type": "works_at",
            "limit": 1,
            "offset": 1,
        },
    )

    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert first.json()["relationships_window"] == {
        "limit": 1,
        "returned": 1,
        "has_more": True,
        "total": 3,
    }
    assert second.json()["relationships_window"] == {
        "limit": 1,
        "returned": 1,
        "has_more": True,
        "total": 3,
    }
    assert first.json()["relationships"][0]["id"] != second.json()["relationships"][0]["id"]

    empty = admin_client.get(
        f"/api/ontology/entities/{source.id}/relationships",
        params={
            "project_id": str(project.id),
            "relationship_type": "works_at",
            "limit": 1,
            "offset": 3,
        },
    )
    assert empty.status_code == 200, empty.text
    assert empty.json()["relationships"] == []
    assert empty.json()["relationships_window"]["total"] == 3


def test_entity_relationship_window_rejects_mismatched_project_context(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    source = _add_entity_with_relationships(db_session, project, relationship_count=1)

    response = admin_client.get(
        f"/api/ontology/entities/{source.id}/relationships",
        params={"project_id": "00000000-0000-0000-0000-000000000001"},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Entity not found"


def _add_entity_with_relationships(
    db_session: Session,
    project: Project,
    *,
    relationship_count: int,
) -> Entity:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Ada",
        mention_count=relationship_count,
    )
    db_session.add(source)
    db_session.flush()
    for index in range(relationship_count):
        target = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="organization",
            canonical_name=f"Lab {index}",
            mention_count=1,
        )
        db_session.add(target)
        db_session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=source.id,
                to_entity_id=target.id,
                relationship_type="works_at",
                properties={"rank": index},
            )
        )
    db_session.commit()
    return source


def test_network_entity_detail_names_the_type_mark(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """The detail panel draws the type's declared mark, the same one the map uses."""

    from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition

    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="person",
            display_name="Person of Record",
            icon="user",
            color="#2a7ab0",
        )
    )
    source = _add_entity_with_relationships(db_session, project, relationship_count=1)

    for path in (
        f"/api/network/entity/{source.id}?project_id={project.id}&relationship_limit=2",
        f"/api/network/entity/{source.id}?project_id={project.id}&relationship_limit=1"
        "&include_relationships=false&include_metrics=false",
    ):
        response = admin_client.get(path)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["entity_type_display_name"] == "Person of Record"
        assert body["entity_type_icon"] == "user"
        assert body["entity_type_color"] == "#2a7ab0"


def test_network_entity_detail_without_a_type_definition_reports_no_mark(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    source = _add_entity_with_relationships(db_session, project, relationship_count=1)

    response = admin_client.get(
        f"/api/network/entity/{source.id}?project_id={project.id}&relationship_limit=2"
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["entity_type_display_name"] is None
    assert body["entity_type_icon"] is None
    assert body["entity_type_color"] is None
