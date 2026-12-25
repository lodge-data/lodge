"""A relationship-filtered directory read chunk by chunk is the full ordered directory."""

from __future__ import annotations

import pytest
from sqlmodel import select

import backend.modules.ontology.related_entity_scan as scan
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.ontology_property_definitions import OntologyPropertyDefinition
from backend.modules.ontology import entity_visibility as visibility_module
from backend.modules.ontology import entity_visibility_page as visibility_page_module
from backend.modules.ontology.entity_order_candidates import OrderCandidates, order_candidates
from backend.modules.ontology.property_values.service import sync_entity_property_values

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

PEOPLE = 60


def _seed(db_session, project):
    """60 people; every third coaches one of four teams, two men's and two women's."""

    db_session.add(
        OntologyPropertyDefinition(
            project_id=project.id, tenant_id=project.tenant_id, name="gender", value_type="string"
        )
    )
    db_session.flush()
    teams = []
    for index, gender in enumerate(["MALE", "MALE", "FEMALE", "FEMALE"]):
        team = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="basketball_team",
            canonical_name=f"Team {index}",
            properties={"gender": gender},
        )
        db_session.add(team)
        db_session.flush()
        sync_entity_property_values(db_session, team)
        teams.append(team)
    men, women = [], []
    for index in range(PEOPLE):
        person = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="person",
            canonical_name=f"Person {index:03d}",
        )
        db_session.add(person)
        db_session.flush()
        if index % 3 == 0:
            team = teams[(index // 3) % 4]
            (men if team.properties["gender"] == "MALE" else women).append(person.canonical_name)
            db_session.add(
                EntityRelationship(
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    from_entity_id=person.id,
                    to_entity_id=team.id,
                    relationship_type="coaches_team",
                    review_status="accepted",
                )
            )
    db_session.commit()
    return sorted(men), sorted(women)


def _walk(client, project, *, gender, order_by="name", limit=4, **extra):
    names, cursor = [], None
    while True:
        params = {
            "project_id": str(project.id),
            "entity_type": "person",
            "relationship_type": "coaches_team",
            "related_entity_type": "basketball_team",
            "related_prop": f"gender:in:{gender}",
            "order_by": order_by,
            "limit": limit,
            "view": "summary",
            **extra,
        }
        if cursor:
            params["cursor"] = cursor
        response = client.get("/api/ontology/entities/page", params=params)
        assert response.status_code == 200, response.text
        body = response.json()
        names.extend(row["canonical_name"] for row in body["items"])
        cursor = body["next_cursor"]
        if not cursor:
            return names


@pytest.fixture
def tiny_chunks(monkeypatch):
    """Chunks of 2-4 people and no small-cohort shortcut, so the walk crosses many."""

    monkeypatch.setattr(scan, "SMALL_COHORT", -1)
    monkeypatch.setattr(scan, "MIN_CHUNK", 2)
    monkeypatch.setattr(scan, "MAX_CHUNK", 4)
    monkeypatch.setattr(scan, "FIRST_CHUNK_PER_ROW", 1)


@pytest.mark.parametrize("order_by,reverse", [("name", False), ("name:desc", True)])
def test_cursor_walk_by_name_is_the_whole_directory_in_order(
    admin_client, db_session, project, tiny_chunks, order_by, reverse
):
    men, women = _seed(db_session, project)
    assert _walk(admin_client, project, gender="MALE,men", order_by=order_by) == sorted(
        men, reverse=reverse
    )
    assert _walk(admin_client, project, gender="FEMALE,MALE", order_by=order_by) == sorted(
        men + women, reverse=reverse
    )


def test_walk_matches_the_full_set_page_by_page(
    admin_client, db_session, project, monkeypatch, tiny_chunks
):
    men, _ = _seed(db_session, project)
    walked = _walk(admin_client, project, gender="MALE,men", limit=3)
    monkeypatch.setattr(scan, "SMALL_COHORT", 10_000)  # the full set, as before
    assert _walk(admin_client, project, gender="MALE,men", limit=3) == walked == men


def test_offset_and_a_walk_abandoned_for_the_full_set_still_agree(
    admin_client, db_session, project, monkeypatch, tiny_chunks
):
    men, _ = _seed(db_session, project)
    monkeypatch.setattr(scan, "SCAN_BUDGET", 6)
    response = admin_client.get(
        "/api/ontology/entities/page",
        params={
            "project_id": str(project.id),
            "entity_type": "person",
            "relationship_type": "coaches_team",
            "related_prop": "gender:in:MALE,men",
            "order_by": "name",
            "limit": 5,
            "offset": 3,
            "view": "summary",
        },
    )
    assert response.status_code == 200, response.text
    assert [row["canonical_name"] for row in response.json()["items"]] == men[3:8]


def test_a_search_narrows_the_walk_without_changing_the_answer(
    admin_client, db_session, project, tiny_chunks
):
    men, _ = _seed(db_session, project)
    got = _walk(admin_client, project, gender="MALE,men", search="Person 03")
    assert got == [name for name in men if "Person 03" in name]


def test_a_small_cohort_is_read_as_one_set(admin_client, db_session, project, monkeypatch):
    men, _ = _seed(db_session, project)
    walked = []
    original = visibility_module.EntityVisibility.restricted_to

    def spy(self, ids):
        walked.append(ids)
        return original(self, ids)

    monkeypatch.setattr(visibility_module.EntityVisibility, "restricted_to", spy)
    assert _walk(admin_client, project, gender="MALE,men") == men
    assert walked == []


def test_chunk_reads_only_the_remaining_page_and_lookahead(
    admin_client, db_session, project, monkeypatch
):
    men, _ = _seed(db_session, project)
    monkeypatch.setattr(scan, "SMALL_COHORT", -1)
    monkeypatch.setattr(scan, "MIN_CHUNK", PEOPLE)
    monkeypatch.setattr(scan, "MAX_CHUNK", PEOPLE)
    original = visibility_module.EntityVisibility.page
    chunk_reads = []

    def observe(self, **kwargs):
        result = original(self, **kwargs)
        if "source_chunk_ids" in self.params:
            chunk_reads.append((len(self.params["source_chunk_ids"]), kwargs["limit"], len(result)))
        return result

    monkeypatch.setattr(visibility_module.EntityVisibility, "page", observe)
    response = admin_client.get(
        "/api/ontology/entities/page",
        params={
            "project_id": str(project.id),
            "entity_type": "person",
            "relationship_type": "coaches_team",
            "related_entity_type": "basketball_team",
            "related_prop": "gender:in:MALE,men",
            "order_by": "name",
            "limit": 5,
            "offset": 3,
            "view": "summary",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert [row["canonical_name"] for row in body["items"]] == men[3:8]
    assert body["has_more"] is True
    # Offset + five results + one lookahead, even when the chunk is much larger.
    assert chunk_reads == [(PEOPLE, 9, 9)]


def test_chunk_pagination_rechecks_relationship_grants(
    db_session, project, admin_user, monkeypatch
):
    from backend.modules.ontology.entity_ordering import parse_entity_order
    from backend.modules.ontology.entity_visibility import entity_visibility
    from backend.modules.ontology.property_filters import parse_property_filters
    from backend.modules.ontology.related_entity_visibility import related_entity_visibility
    from backend.tests.integration.access.test_operation_runs_access import _as
    from backend.tests.support.guest_access import (
        define_dimension,
        grant_principal,
        restrict_record,
    )

    men, _ = _seed(db_session, project)
    first = db_session.exec(
        select(Entity).where(Entity.project_id == project.id, Entity.canonical_name == men[0])
    ).one()
    edge = db_session.exec(
        select(EntityRelationship).where(EntityRelationship.from_entity_id == first.id)
    ).one()
    keys = define_dimension(db_session, project, "related-page-grants", ["staff"])
    restrict_record(db_session, keys, "entity_relationships", edge.id, "staff")
    monkeypatch.setattr(scan, "SMALL_COHORT", -1)
    monkeypatch.setattr(scan, "MIN_CHUNK", PEOPLE)
    monkeypatch.setattr(scan, "MAX_CHUNK", PEOPLE)
    order = parse_entity_order("name", definitions_by_name={})

    def page():
        plain = entity_visibility(
            db_session, project_id=project.id, tenant_id=project.tenant_id, entity_type="person"
        )
        related = related_entity_visibility(
            plain,
            relationship_type="coaches_team",
            direction="outgoing",
            related_entity_type="basketball_team",
            related_property_filters=parse_property_filters(["gender:in:MALE,men"]),
        )
        return scan.related_page(
            plain,
            related,
            order=order,
            cursor_entity_id=None,
            limit=6,
            offset=0,
            compact=True,
            projected_fields=(),
        )

    with _as(project, admin_user) as principal:
        assert [row.canonical_name for row in page()] == men[1:7]
        grant_principal(db_session, keys, principal, "staff")
        assert [row.canonical_name for row in page()] == men[:6]


def test_name_candidates_give_the_same_page_as_the_unrestricted_query(
    admin_client, db_session, project, monkeypatch
):
    _seed(db_session, project)

    def names(**extra):
        response = admin_client.get(
            "/api/ontology/entities/page",
            params={"project_id": str(project.id), "entity_type": "person", **extra},
        )
        assert response.status_code == 200, response.text
        return [row["canonical_name"] for row in response.json()["items"]]

    calls = []

    def spy(*args, **kwargs):
        calls.append(order_candidates(*args, **kwargs))
        return calls[-1]

    monkeypatch.setattr(visibility_page_module, "order_candidates", spy)
    for order_by in ("name", "name:desc"):
        fast = names(order_by=order_by, limit=7, view="summary")
        deep = names(order_by=order_by, limit=7, offset=20, view="summary")
        everything = names(order_by=order_by, limit=100, view="summary")
        monkeypatch.setattr(visibility_page_module, "order_candidates", lambda *a, **k: None)
        assert fast == names(order_by=order_by, limit=7, view="summary")
        assert deep == names(order_by=order_by, limit=7, offset=20, view="summary")
        assert everything == names(order_by=order_by, limit=100, view="summary")
        monkeypatch.setattr(visibility_page_module, "order_candidates", spy)
    assert all(isinstance(call, OrderCandidates) for call in calls)
    # Fewer people than the window: the scan read them all, so even the short page proves.
    assert any(call.exhaustive for call in calls)


def test_visibility_count_and_page_follow_current_record_grants(db_session, project, admin_user):
    from backend.modules.ontology.entity_ordering import parse_entity_order
    from backend.modules.ontology.entity_visibility import entity_visibility
    from backend.tests.integration.access.test_operation_runs_access import _as
    from backend.tests.support.guest_access import (
        define_dimension,
        grant_principal,
        restrict_entity,
    )

    rows = [
        Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="person",
            canonical_name=name,
        )
        for name in ("Open", "Guarded")
    ]
    db_session.add_all(rows)
    db_session.flush()
    keys = define_dimension(db_session, project, "scan", ["staff"])
    restrict_entity(db_session, keys, rows[1].id, "staff")
    with _as(project, admin_user) as principal:
        for cleared in (False, True):
            if cleared:
                grant_principal(db_session, keys, principal, "staff")
            view = entity_visibility(db_session, project_id=project.id, tenant_id=project.tenant_id)
            page = view.page(order=parse_entity_order("name", definitions_by_name={}), limit=10)
            assert view.count() == (2 if cleared else 1)
            assert [row.canonical_name for row in page] == (
                ["Guarded", "Open"] if cleared else ["Open"]
            )
