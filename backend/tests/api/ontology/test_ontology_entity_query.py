"""Ordered, projected, cursor-paged and batched entity reads for apps."""

from __future__ import annotations

import base64
import json
import uuid
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.api.ontology import entity_query
from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.models.projects.projects import Project
from backend.modules.ontology.entity_visibility import EntityVisibility
from backend.modules.ontology.property_values.service import sync_entity_property_values
from backend.modules.ontology.timeseries.observations import insert_entity_timeseries_observation
from backend.modules.permissions import add_member
from backend.tests.support.guest_access import define_dimension, grant_principal
from backend.tests.support.protected_values import protect_property

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

PLAYERS = (("Ada", 0.91), ("Bea", 0.42), ("Cal", 0.77), ("Dee", None), ("Eve", 0.42))


def _seed_players(db_session: Session, project: Project) -> dict[str, Entity]:
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="rating",
            value_type="number",
        )
    )
    db_session.flush()
    entities: dict[str, Entity] = {}
    for name, rating in PLAYERS:
        properties = {"position": "G"} if rating is None else {"position": "G", "rating": rating}
        entity = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="player",
            canonical_name=name,
            aliases=[name],
            properties=properties,
            mention_count=1,
            context_summary="",
        )
        db_session.add(entity)
        db_session.flush()
        sync_entity_property_values(db_session, entity)
        entities[name] = entity
    db_session.commit()
    return entities


def _page(client: TestClient, project: Project, **params: object) -> dict:
    query: dict[str, object] = {"project_id": str(project.id), "entity_type": "player"}
    query.update(params)
    response = client.get("/api/ontology/entities/page", params=query)
    assert response.status_code == 200, response.text
    return response.json()


def test_page_orders_by_property_and_walks_cursor_without_overlap(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed_players(db_session, project)

    names: list[str] = []
    cursor: str | None = None
    pages = 0
    while True:
        body = _page(
            admin_client,
            project,
            order_by="rating:desc",
            fields=["rating"],
            limit=2,
            include_total="true",
            **({"cursor": cursor} if cursor else {}),
        )
        pages += 1
        names.extend(row["canonical_name"] for row in body["items"])
        assert body["total"] == 5
        assert body["limit"] == 2
        if not body["has_more"]:
            assert body["next_cursor"] is None
            break
        cursor = body["next_cursor"]
        assert cursor
    # Ties (Bea, Eve at 0.42) break on id; the unrated player sorts last.
    assert pages == 3
    assert names[:2] == ["Ada", "Cal"]
    assert set(names[2:4]) == {"Bea", "Eve"}
    assert names[4] == "Dee"
    assert len(set(names)) == 5


def test_page_projects_fields_and_caps_full_rows(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    _seed_players(db_session, project)

    projected = _page(admin_client, project, fields=["rating"], order_by="name", limit=500)
    first = projected["items"][0]
    assert first["canonical_name"] == "Ada"
    assert first["properties"] == {"rating": 0.91}
    assert set(first) == {
        "id",
        "entity_type",
        "canonical_name",
        "mention_count",
        "created_at",
        "updated_at",
        "properties",
        "avatar_url",
    }

    ascending = _page(admin_client, project, order_by="rating:asc", view="summary", limit=1000)
    ascending_names = [row["canonical_name"] for row in ascending["items"]]
    assert set(ascending_names[:2]) == {"Bea", "Eve"}
    assert ascending_names[2] == "Cal"
    assert ascending["items"][-1]["canonical_name"] == "Dee"
    assert "properties" not in ascending["items"][0]

    full = _page(admin_client, project, limit=200)
    assert "profile" in full["items"][0]

    too_wide = admin_client.get(
        "/api/ontology/entities/page",
        params={"project_id": str(project.id), "limit": 201},
    )
    assert too_wide.status_code == 422
    bad_order = admin_client.get(
        "/api/ontology/entities/page",
        params={"project_id": str(project.id), "order_by": "rating:sideways"},
    )
    assert bad_order.status_code == 422
    both = admin_client.get(
        "/api/ontology/entities/page",
        params={"project_id": str(project.id), "cursor": "abc", "offset": 3},
    )
    assert both.status_code == 422
    bad_cursor = admin_client.get(
        "/api/ontology/entities/page",
        params={"project_id": str(project.id), "cursor": "not-a-cursor"},
    )
    assert bad_cursor.status_code == 422


def test_projected_page_reports_cell_budget_limit(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_players(db_session, project)
    monkeypatch.setattr(entity_query, "MAX_PROJECTED_CELLS", 4)

    body = _page(
        admin_client,
        project,
        fields=["rating", "position"],
        limit=5,
    )

    assert body["requested_limit"] == 5
    assert body["effective_limit"] == body["limit"] == 2
    assert len(body["items"]) == 2
    assert body["has_more"] is True


def test_snapshot_fields_share_the_projected_cell_budget(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_players(db_session, project)
    monkeypatch.setattr(entity_query, "MAX_PROJECTED_CELLS", 6)

    response = admin_client.get(
        "/api/ontology/entities/page",
        params={
            "project_id": str(project.id),
            "fields": ["rating", "position"],
            "snapshot_fields": ["games"],
            "snapshot_as_of": "2025-02-01T00:00:00Z",
            "limit": 5,
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["requested_limit"] == 5
    assert body["effective_limit"] == body["limit"] == 2


def test_first_page_total_uses_the_page_query(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _seed_players(db_session, project)

    def unexpected_count(*args, **kwargs):
        raise AssertionError("The first page must not repeat the visibility query for its total")

    monkeypatch.setattr(EntityVisibility, "count", unexpected_count)
    body = _page(admin_client, project, view="summary", include_total=True, limit=2)

    assert body["total"] == len(PLAYERS)
    assert len(body["items"]) == 2


def test_page_ordering_cannot_leak_a_protected_property(
    user_client: TestClient,
    db_session: Session,
    normal_user: User,
    project: Project,
) -> None:
    players = _seed_players(db_session, project)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    defined = define_dimension(db_session, project, "scouting", ["staff"])
    protect_property(db_session, defined, players["Ada"].id, "rating", "staff")
    db_session.commit()

    body = _page(user_client, project, order_by="rating:desc", fields=["rating"], limit=10)
    names = [row["canonical_name"] for row in body["items"]]
    # Ada holds the top rating but sorts with the unrated tail for this caller,
    # and the value itself is withheld from the projection.
    assert names[0] == "Cal"
    assert set(names[-2:]) == {"Ada", "Dee"}
    ada = next(row for row in body["items"] if row["canonical_name"] == "Ada")
    assert ada["properties"].get("rating") != 0.91

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "staff")
    db_session.commit()
    cleared = _page(user_client, project, order_by="rating:desc", fields=["rating"], limit=10)
    assert cleared["items"][0]["canonical_name"] == "Ada"
    assert cleared["items"][0]["properties"] == {"rating": 0.91}


def test_batch_entities_keeps_request_order_and_omits_hidden_ids(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    players = _seed_players(db_session, project)
    other_project = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other",
        description="",
        owner_id=admin_user.id,
    )
    db_session.add(other_project)
    db_session.flush()
    foreign = Entity(
        project_id=other_project.id,
        tenant_id=project.tenant_id,
        entity_type="player",
        canonical_name="Foreign",
        mention_count=1,
    )
    db_session.add(foreign)
    db_session.commit()

    response = admin_client.post(
        "/api/ontology/entities/batch",
        params={"project_id": str(project.id)},
        json={
            "entity_ids": [
                str(players["Cal"].id),
                str(foreign.id),
                str(uuid.uuid4()),
                str(players["Ada"].id),
                str(players["Cal"].id),
            ],
            "fields": ["rating", "position"],
        },
    )
    assert response.status_code == 200, response.text
    rows = response.json()["items"]
    assert [row["canonical_name"] for row in rows] == ["Cal", "Ada"]
    assert rows[0]["properties"] == {"rating": 0.77, "position": "G"}

    too_many = admin_client.post(
        "/api/ontology/entities/batch",
        params={"project_id": str(project.id)},
        json={"entity_ids": [str(uuid.uuid4()) for _ in range(1001)]},
    )
    assert too_many.status_code == 422


def test_batch_relationships_returns_one_window_per_visible_entity(
    admin_client: TestClient, db_session: Session, project: Project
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
    for name in ("Ada", "Bea", "Cal"):
        db_session.add(
            EntityRelationship(
                tenant_id=project.tenant_id,
                project_id=project.id,
                from_entity_id=players[name].id,
                to_entity_id=team.id,
                relationship_type="played_for",
                properties={},
            )
        )
    db_session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=players["Ada"].id,
            to_entity_id=players["Bea"].id,
            relationship_type="teammate_of",
            properties={},
        )
    )
    db_session.commit()

    response = admin_client.post(
        "/api/ontology/entities/relationships/batch",
        params={"project_id": str(project.id)},
        json={
            "entity_ids": [str(players["Ada"].id), str(players["Dee"].id), str(uuid.uuid4())],
            "limit_per_entity": 1,
        },
    )
    assert response.status_code == 200, response.text
    items = {item["entity_id"]: item for item in response.json()["items"]}
    assert set(items) == {str(players["Ada"].id), str(players["Dee"].id)}
    ada = items[str(players["Ada"].id)]
    assert ada["relationships_window"] == {
        "limit": 1,
        "returned": 1,
        "has_more": True,
        "total": 2,
    }
    assert items[str(players["Dee"].id)]["relationships_window"]["total"] == 0

    typed = admin_client.post(
        "/api/ontology/entities/relationships/batch",
        params={"project_id": str(project.id)},
        json={"entity_ids": [str(players["Ada"].id)], "relationship_type": "played_for"},
    )
    assert typed.status_code == 200, typed.text
    window = typed.json()["items"][0]
    assert window["relationships_window"]["total"] == 1
    assert window["relationships"][0]["relationship_type"] == "played_for"


def test_batch_snapshot_resolves_values_for_many_entities_at_once(
    admin_client: TestClient, db_session: Session, project: Project, admin_user: User
) -> None:
    players = _seed_players(db_session, project)
    for name, points in (("Ada", [12, 20]), ("Bea", [7])):
        for index, value in enumerate(points):
            insert_entity_timeseries_observation(
                db_session,
                entity=players[name],
                property_name="points",
                observed_at=datetime(2025, 11, 1 + index, tzinfo=UTC),
                value=value,
                value_type="number",
                evidence="box score",
                actor_id=admin_user.id,
            )
    insert_entity_timeseries_observation(
        db_session,
        entity=players["Ada"],
        property_name="minutes",
        observed_at=datetime(2025, 11, 1, tzinfo=UTC),
        value=31,
        value_type="number",
        evidence="box score",
        actor_id=admin_user.id,
    )
    db_session.commit()

    response = admin_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json={
            "entity_ids": [str(players["Ada"].id), str(players["Bea"].id), str(players["Cal"].id)],
            "as_of": "2025-11-01T12:00:00Z",
            "property_names": ["points"],
        },
    )
    assert response.status_code == 200, response.text
    items = {item["entity_id"]: item for item in response.json()["items"]}
    assert len(items) == 3
    ada_values = {
        value["property_name"]: value for value in items[str(players["Ada"].id)]["values"]
    }
    assert set(ada_values) == {"points"}
    # The later observation (Nov 2) is after as_of, so Nov 1's value stands.
    assert ada_values["points"]["value"] == 12
    assert ada_values["points"]["last_observed_at"].startswith("2025-11-02")
    bea = items[str(players["Bea"].id)]["values"]
    assert bea[0]["value"] == 7
    assert items[str(players["Cal"].id)]["values"] == []

    everything = admin_client.post(
        "/api/ontology/entities/timeseries-snapshot/batch",
        params={"project_id": str(project.id)},
        json={"entity_ids": [str(players["Ada"].id)], "as_of": "2025-12-01T00:00:00Z"},
    )
    assert everything.status_code == 200, everything.text
    names = sorted(value["property_name"] for value in everything.json()["items"][0]["values"])
    assert names == ["minutes", "points"]


def test_page_ordering_and_cursor_are_blind_to_protected_values(
    user_client: TestClient,
    db_session: Session,
    normal_user: User,
    project: Project,
) -> None:
    players = _seed_players(db_session, project)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    defined = define_dimension(db_session, project, "scouting", ["staff"])
    protect_property(db_session, defined, players["Ada"].id, "rating", "staff")
    db_session.commit()

    first = _page(user_client, project, order_by="rating:desc", fields=["rating"], limit=1)
    # Ada holds the top rating, but a viewer without the clearance sees her
    # sorted with the unrated tail; the cursor names a row, never a value.
    assert first["items"][0]["canonical_name"] == "Cal"
    assert first["has_more"] is True
    decoded = json.loads(base64.urlsafe_b64decode(first["next_cursor"] + "=="))
    assert set(decoded) == {"i", "o"}
    assert decoded["o"] == "rating:desc"

    names = [row["canonical_name"] for row in first["items"]]
    cursor = first["next_cursor"]
    while cursor:
        body = _page(
            user_client, project, order_by="rating:desc", fields=["rating"], limit=1, cursor=cursor
        )
        names.extend(row["canonical_name"] for row in body["items"])
        cursor = body["next_cursor"]
    assert names[:3] == ["Cal", "Bea", "Eve"] or names[:3] == ["Cal", "Eve", "Bea"]
    assert set(names[3:]) == {"Ada", "Dee"}
    ada_row = next(
        row
        for row in _page(user_client, project, fields=["rating"], limit=10)["items"]
        if row["canonical_name"] == "Ada"
    )
    assert ada_row["properties"].get("rating") != 0.91

    # A cursor minted for one ordering cannot continue another.
    mismatch = user_client.get(
        "/api/ontology/entities/page",
        params={"project_id": str(project.id), "order_by": "name", "cursor": first["next_cursor"]},
    )
    assert mismatch.status_code == 422


def _seed_headlines(db_session: Session, project: Project) -> list[str]:
    """Five headlines published within one day, seeded out of order."""
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="published_at",
            value_type="date",
        )
    )
    db_session.flush()
    minutes = ["08:15", "23:01", "12:40", "00:05", "19:30"]
    for index, clock in enumerate(minutes):
        entity = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="player",
            canonical_name=f"headline-{index}",
            aliases=[],
            properties={"published_at": f"2026-09-19T{clock}:00+00:00"},
            mention_count=1,
            context_summary="",
        )
        db_session.add(entity)
        db_session.flush()
        sync_entity_property_values(db_session, entity)
    db_session.commit()
    return sorted(minutes, reverse=True)


def test_page_orders_same_day_timestamps_by_their_time_of_day(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    """A date property usually names an instant. Ordering on the day alone
    made the newest headline of today whichever row Postgres reached first."""
    newest_first = _seed_headlines(db_session, project)

    body = _page(
        admin_client,
        project,
        order_by="published_at:desc",
        fields=["published_at"],
        limit=10,
    )
    times = [item["properties"]["published_at"][11:16] for item in body["items"]]
    assert times == newest_first, times

    ascending = _page(
        admin_client,
        project,
        order_by="published_at:asc",
        fields=["published_at"],
        limit=10,
    )
    assert [item["properties"]["published_at"][11:16] for item in ascending["items"]] == list(
        reversed(newest_first)
    )


def test_page_cursor_walks_same_day_timestamps_without_overlap(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    newest_first = _seed_headlines(db_session, project)
    seen: list[str] = []
    cursor: str | None = None
    for _ in range(len(newest_first)):
        params: dict[str, object] = {
            "order_by": "published_at:desc",
            "fields": ["published_at"],
            "limit": 1,
        }
        if cursor is not None:
            params["cursor"] = cursor
        body = _page(admin_client, project, **params)
        seen.extend(item["properties"]["published_at"][11:16] for item in body["items"])
        cursor = body.get("next_cursor")
        if cursor is None:
            break
    assert seen == newest_first, seen


def test_a_bare_day_still_orders_without_being_given_a_time(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    """A value that never named a time must not be handed a midnight it
    does not have; it still sorts against the values that did."""
    db_session.add(
        OntologyPropertyDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="published_at",
            value_type="date",
        )
    )
    db_session.flush()
    for name, raw in (
        ("bare-earlier", "2026-09-18"),
        ("timed-later", "2026-09-19T09:00:00+00:00"),
    ):
        entity = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="player",
            canonical_name=name,
            aliases=[],
            properties={"published_at": raw},
            mention_count=1,
            context_summary="",
        )
        db_session.add(entity)
        db_session.flush()
        sync_entity_property_values(db_session, entity)
    db_session.commit()

    body = _page(admin_client, project, order_by="published_at:desc", limit=10)
    assert [item["canonical_name"] for item in body["items"]] == [
        "timed-later",
        "bare-earlier",
    ]


@pytest.mark.parametrize("view", ["summary", "full"])
def test_an_edited_record_moves_to_the_front_of_updated_order(
    admin_client: TestClient, db_session: Session, project: Project, view: str
) -> None:
    """Integrations poll ``updated_at:desc`` to see changes. An edit through the
    API must advance the record's ``updated_at`` and put it first."""
    players = _seed_players(db_session, project)
    edited = players["Cal"]

    before = _page(admin_client, project, order_by="updated_at:desc", view=view, limit=100)
    stamps = {row["id"]: row["updated_at"] for row in before["items"]}
    assert all(stamps.values())
    assert all(row["created_at"] for row in before["items"])

    response = admin_client.patch(
        f"/api/ontology/entities/{edited.id}/profile",
        json={"properties": {"position": "F"}, "corrects": ["position"]},
    )
    assert response.status_code == 200, response.text

    after = _page(admin_client, project, order_by="updated_at:desc", view=view, limit=100)
    first = after["items"][0]
    assert first["id"] == str(edited.id)
    assert datetime.fromisoformat(first["updated_at"]) > datetime.fromisoformat(
        stamps[str(edited.id)]
    )


def test_an_alias_edit_moves_the_record_to_the_front_of_updated_order(
    admin_client: TestClient, db_session: Session, project: Project
) -> None:
    players = _seed_players(db_session, project)
    edited = players["Ada"]
    before = _page(admin_client, project, order_by="updated_at:desc", view="summary", limit=100)
    stamp = next(row["updated_at"] for row in before["items"] if row["id"] == str(edited.id))

    response = admin_client.patch(
        f"/api/ontology/entities/{edited.id}/profile",
        json={"aliases": ["Ada", "A. Lovelace"]},
    )
    assert response.status_code == 200, response.text

    after = _page(admin_client, project, order_by="updated_at:desc", view="summary", limit=100)
    assert after["items"][0]["id"] == str(edited.id)
    assert datetime.fromisoformat(after["items"][0]["updated_at"]) > datetime.fromisoformat(stamp)
