from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import bindparam, text
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_network_search_pages_complete_filtered_results(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name="Atlas Coach One",
        ),
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="person",
            canonical_name="Atlas Coach Two",
        ),
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="basketball_team",
            canonical_name="Atlas Program",
        ),
    ]
    db_session.add_all(entities)
    db_session.commit()

    first = admin_client.get(
        "/api/network/search",
        params={
            "project_id": str(project.id),
            "q": "Atlas",
            "entity_type": "person",
            "limit": 1,
        },
    )
    assert first.status_code == 200, first.text
    assert first.json() == {
        "results": [
            {
                "id": first.json()["results"][0]["id"],
                "canonical_name": "Atlas Coach One",
                "entity_type": "person",
                "mention_count": 1,
            }
        ],
        "total": 2,
        "limit": 1,
        "offset": 0,
        "has_more": True,
        "next_offset": 1,
    }

    second = admin_client.get(
        "/api/network/search",
        params={
            "project_id": str(project.id),
            "q": "Atlas",
            "entity_type": "person",
            "limit": 1,
            "offset": 1,
        },
    )
    assert second.status_code == 200, second.text
    assert second.json()["total"] == 2
    assert second.json()["has_more"] is False
    assert second.json()["next_offset"] is None
    assert [row["canonical_name"] for row in second.json()["results"]] == ["Atlas Coach Two"]

    empty = admin_client.get(
        "/api/network/search",
        params={
            "project_id": str(project.id),
            "q": "Atlas",
            "entity_type": "person",
            "limit": 1,
            "offset": 2,
        },
    )
    assert empty.status_code == 200, empty.text
    assert empty.json()["results"] == []
    assert empty.json()["total"] == 2


def test_network_search_puts_the_entity_named_for_the_query_above_headlines_that_start_with_it(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    """ "Hormuz" must find the Strait of Hormuz before three headlines that
    happen to begin with the word, and an exact name still comes first."""
    names = [
        ("route_chokepoint", "Strait of Hormuz"),
        ("news_item", "Hormuz oil flows rising as Gulf producers ramp up exports"),
        ("news_item", "Hormuz remains closed until military actions end, minister says"),
        ("news_item", "Hormuz disruption to keep oil prices firm through the quarter"),
        ("country", "Hormuz"),
    ]
    entities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type=entity_type,
            canonical_name=name,
        )
        for entity_type, name in names
    ]
    db_session.add_all(entities)
    db_session.commit()
    db_session.execute(
        text(
            "UPDATE entity_search_terms SET mention_count = 5 "
            "WHERE entity_id IN :headline_ids AND term_kind = 'canonical'"
        ).bindparams(bindparam("headline_ids", expanding=True)),
        {"headline_ids": [entity.id for entity in entities if entity.entity_type == "news_item"]},
    )
    db_session.commit()

    response = admin_client.get(
        "/api/network/search",
        params={"project_id": str(project.id), "q": "Hormuz"},
    )
    assert response.status_code == 200, response.text
    ordered = [row["canonical_name"] for row in response.json()["results"]]
    assert ordered[:2] == ["Hormuz", "Strait of Hormuz"]
    assert all(name.startswith("Hormuz ") for name in ordered[2:])
