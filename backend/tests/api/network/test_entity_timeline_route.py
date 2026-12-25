"""The annotated timeline route an entity profile reads.

One request has to describe a career: the games as instants, the stint as a
range, both named in words a reader recognises, and the caveats stated rather
than hidden. These tests hold that shape, and hold the route shut for a caller
outside the project.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

SEASON_START = datetime(2024, 11, 4, tzinfo=UTC)


def test_timeline_separates_single_instant_games_from_a_team_stint(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    player = _player_with_a_season(db_session, project, game_count=4)

    response = admin_client.get(f"/api/ontology/entities/{player.id}/timeline")
    assert response.status_code == 200, response.text
    body = response.json()

    lanes = {lane["key"]: lane for lane in body["lanes"]}
    games = lanes["played_in:outgoing"]
    stint = lanes["plays_for:outgoing"]

    # Each game is one dated observation, so it is a marker. The stint states a
    # window, so it is a bar. Drawing both the same way is the failure this
    # whole surface exists to avoid.
    assert games["count"] == 4
    assert {annotation["kind"] for annotation in games["annotations"]} == {"event"}
    assert [annotation["kind"] for annotation in stint["annotations"]] == ["span"]
    assert stint["annotations"][0]["open_end"] is True
    assert stint["annotations"][0]["end"] is None


def test_timeline_names_everything_in_product_language(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    player = _player_with_a_season(db_session, project, game_count=1)

    body = admin_client.get(f"/api/ontology/entities/{player.id}/timeline").json()
    lanes = {lane["key"]: lane for lane in body["lanes"]}

    assert lanes["plays_for:outgoing"]["label"] == "Plays for"
    stint = lanes["plays_for:outgoing"]["annotations"][0]
    assert stint["label"] == "Wisconsin Badgers"
    assert stint["relationship_label"] == "Plays for"
    assert stint["target_entity_type"] == "team"
    # The raw type stays beside the readable one for expert drill-down.
    assert stint["relationship_type"] == "plays_for"
    assert lanes["played_in:outgoing"]["annotations"][0]["direction"] == "outgoing"


def test_timeline_counts_undated_connections_instead_of_placing_them(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    player = _player_with_a_season(db_session, project, game_count=1)
    coach = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Gregor Tarn",
    )
    db_session.add(coach)
    db_session.flush()
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=player.id,
            to_entity_id=coach.id,
            relationship_type="coached_by",
            properties={},
        )
    )
    db_session.commit()

    body = admin_client.get(f"/api/ontology/entities/{player.id}/timeline").json()

    # Placing it at the epoch would put a fake mark in 1970 and stretch every
    # other lane's axis to reach it. Dropping it silently would read as "this
    # player has no coach". Counting it is the only honest option.
    assert body["undated_count"] == 1
    assert "coached_by:outgoing" not in {lane["key"] for lane in body["lanes"]}


def test_timeline_summarises_a_lane_it_cannot_draw_in_full(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    player = _player_with_a_season(db_session, project, game_count=12)

    response = admin_client.get(
        f"/api/ontology/entities/{player.id}/timeline",
        params={"max_annotations": 4},
    )
    assert response.status_code == 200, response.text
    games = next(lane for lane in response.json()["lanes"] if lane["key"] == "played_in:outgoing")

    assert games["truncated"] is True
    assert games["count"] == 12
    assert len(games["annotations"]) == 4
    # The density histogram is what keeps a capped lane truthful: it still
    # accounts for every row, including the ones the cap withheld.
    assert sum(bucket["count"] for bucket in games["density"]) == 12


def test_timeline_reports_the_range_it_covers(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    player = _player_with_a_season(db_session, project, game_count=3)

    body = admin_client.get(f"/api/ontology/entities/{player.id}/timeline").json()

    assert body["start"].startswith("2024-11-04")
    assert body["has_open_ended"] is True
    assert body["truncated"] is False
    assert body["scanned"] == body["total"] == 4


def test_timeline_is_closed_to_a_caller_outside_the_project(
    user_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    player = _player_with_a_season(db_session, project, game_count=1)

    response = user_client.get(f"/api/ontology/entities/{player.id}/timeline")
    assert response.status_code in {403, 404}, response.text


def test_timeline_404s_for_an_entity_that_is_not_there(
    admin_client: TestClient,
) -> None:
    response = admin_client.get(f"/api/ontology/entities/{uuid.uuid4()}/timeline")
    assert response.status_code == 404, response.text


def _player_with_a_season(
    db_session: Session,
    project: Project,
    game_count: int,
) -> Entity:
    """A player, the team he plays for, and one edge per game he appeared in."""

    player = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Jonah Tansley",
    )
    team = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="team",
        canonical_name="Wisconsin Badgers",
    )
    db_session.add(player)
    db_session.add(team)
    db_session.flush()
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=player.id,
            to_entity_id=team.id,
            relationship_type="plays_for",
            properties={},
            valid_from=SEASON_START,
            valid_to=None,
        )
    )
    for index in range(game_count):
        played_on = SEASON_START + timedelta(days=index * 3)
        game = Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="game",
            canonical_name=f"Game {index + 1}",
        )
        db_session.add(game)
        db_session.flush()
        db_session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=player.id,
                to_entity_id=game.id,
                relationship_type="played_in",
                properties={},
                # A time-series mapping dates an edge from one observation, so
                # both bounds are the same instant. That is what makes it a
                # marker rather than a zero-width bar.
                valid_from=played_on,
                valid_to=played_on,
            )
        )
    db_session.commit()
    return player
