"""Compact ontology directory and adjacency performance behavior."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.ontology import entity_hydration
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.ontology.read_models import entity_windows
from backend.tests.api.ontology.test_ontology_entity_query import PLAYERS, _page, _seed_players

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_summary_directory_carries_identity_rows_without_full_hydration(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_players(db_session, project)

    def unexpected_hydration(*args, **kwargs):
        raise AssertionError("compact summary directories must not hydrate entities again")

    monkeypatch.setattr(entity_hydration, "entity_summaries_by_id", unexpected_hydration)
    body = _page(
        admin_client,
        project,
        view="summary",
        include_total=True,
        limit=2,
    )

    assert body["total"] == len(PLAYERS)
    assert len(body["items"]) == 2
    assert {row["canonical_name"] for row in body["items"]} <= {name for name, _ in PLAYERS}
    assert all("properties" not in row and "profile" not in row for row in body["items"])


def test_summary_directory_ignores_projection_when_filtered(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _seed_players(db_session, project)

    response = admin_client.get(
        "/api/ontology/entities/page",
        params={
            "project_id": str(project.id),
            "entity_type": "player",
            "prop": "rating:gt:0",
            "fields": "rating",
            "view": "summary",
            "include_total": "true",
            "limit": 2,
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["total"] == len(PLAYERS) - 1
    assert len(body["items"]) == 2
    assert all("properties" not in row and "profile" not in row for row in body["items"])


def test_summary_directory_total_does_not_use_window_count(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_players(db_session, project)
    executed: list[str] = []
    original_execute = Session.execute

    def capture_execute(self, statement, *args, **kwargs):
        executed.append(str(statement))
        return original_execute(self, statement, *args, **kwargs)

    monkeypatch.setattr(Session, "execute", capture_execute)
    body = _page(admin_client, project, view="summary", include_total=True, limit=2)
    projected = _page(admin_client, project, fields=["rating"], include_total=True, limit=2)

    assert body["total"] == len(PLAYERS)
    assert projected["total"] == len(PLAYERS)
    assert not any("count(*) over" in statement.lower() for statement in executed)


def test_summary_adjacency_uses_compact_relationship_rows(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    players = _seed_players(db_session, project)
    team = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="team",
        canonical_name="Harbor",
        mention_count=1,
    )
    db_session.add(team)
    db_session.flush()
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=players["Ada"].id,
        to_entity_id=team.id,
        relationship_type="played_for",
        properties={"large_unused_payload": "not read"},
    )
    db_session.add(relationship)
    db_session.commit()

    def unexpected_full_hydration(*args, **kwargs):
        raise AssertionError("summary adjacency must not hydrate full relationships")

    monkeypatch.setattr(entity_windows, "relationships_by_id", unexpected_full_hydration)
    response = admin_client.post(
        "/api/ontology/entities/relationships/batch",
        params={"project_id": str(project.id)},
        json={
            "entity_ids": [str(players["Ada"].id)],
            "limit_per_entity": 1,
            "view": "summary",
        },
    )

    assert response.status_code == 200, response.text
    item = response.json()["items"][0]
    assert item["relationships"][0]["relationship_type"] == "played_for"
