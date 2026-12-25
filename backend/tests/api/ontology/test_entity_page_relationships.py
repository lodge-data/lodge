"""Projected pages include bounded, governed links without per-row requests."""

import pytest
from sqlmodel import select

from backend.api.ontology import entity_page_relationships
from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.knowledge.entities import Entity
from backend.modules.permissions import add_member
from backend.modules.permissions.disclosure import public_disclosure
from backend.tests.api.ontology.test_entity_relationship_windows import (
    _add_entity_with_relationships,
)
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_operation,
)

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _page(client, project, **params):
    return client.get(
        "/api/ontology/entities/page",
        params={"project_id": str(project.id), "entity_type": "person", **params},
    )


def test_page_links_are_opt_in_batched_and_report_overflow(
    admin_client, db_session, project, monkeypatch
):
    for _ in range(3):
        _add_entity_with_relationships(db_session, project, relationship_count=3)
    original = entity_page_relationships.relationship_read_model_windows_for_entities
    calls = []

    def record(*args, **kwargs):
        calls.append(kwargs["entity_ids"])
        return original(*args, **kwargs)

    monkeypatch.setattr(
        entity_page_relationships, "relationship_read_model_windows_for_entities", record
    )
    plain = _page(admin_client, project)
    assert plain.status_code == 200, plain.text
    assert not calls
    assert all("relationships" not in row for row in plain.json()["items"])
    response = _page(admin_client, project, relationship_limit=2)
    assert response.status_code == 200, response.text
    assert len(calls) == 1 and len(calls[0]) == 3
    for row in response.json()["items"]:
        assert len(row["relationships"]) == 2
        assert row["relationships_window"] == {
            "limit": 2,
            "returned": 2,
            "has_more": True,
            "total": 3,
        }
        assert all(link["from_entity_id"] == row["id"] for link in row["relationships"])


@pytest.mark.parametrize("limit", [-1, 11])
def test_page_rejects_unbounded_link_windows(admin_client, project, limit):
    response = _page(admin_client, project, relationship_limit=limit)
    assert response.status_code == 422


def test_empty_page_does_not_query_links(admin_client, project, monkeypatch):
    def unexpected(*args, **kwargs):
        pytest.fail("An empty page must not read relationships")

    monkeypatch.setattr(
        entity_page_relationships, "relationship_read_model_windows_for_entities", unexpected
    )
    response = _page(admin_client, project, relationship_limit=2)
    assert response.status_code == 200, response.text
    assert response.json()["items"] == []


def _viewer(db_session, project, normal_user):
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )


def test_page_links_do_not_disclose_a_restricted_endpoint(
    user_client, db_session, project, normal_user
):
    _add_entity_with_relationships(db_session, project, relationship_count=1)
    target = db_session.exec(
        select(Entity).where(Entity.project_id == project.id, Entity.entity_type == "organization")
    ).one()
    target.canonical_name = "Confidential organization"
    db_session.add(target)
    _viewer(db_session, project, normal_user)
    db_session.commit()
    target_id = target.id
    defined = define_dimension(db_session, project, "org_access", ["staff"])
    restrict_entity(db_session, defined, target_id, "staff")
    db_session.commit()

    response = _page(user_client, project, relationship_limit=2)
    assert response.status_code == 200, response.text
    assert "Confidential organization" not in response.text
    assert str(target_id) not in response.text
    for row in response.json()["items"]:
        assert row["relationships"] == []

    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "staff")
    db_session.commit()
    cleared = _page(user_client, project, relationship_limit=2)
    assert cleared.status_code == 200, cleared.text
    assert str(target_id) in cleared.text


def test_a_restricted_parent_is_not_listed_and_does_not_expand_links(
    user_client, db_session, project, normal_user
):
    source = _add_entity_with_relationships(db_session, project, relationship_count=1)
    _viewer(db_session, project, normal_user)
    db_session.commit()
    source_id = source.id
    defined = define_dimension(db_session, project, "person_access", ["staff"])
    restrict_entity(db_session, defined, source_id, "staff")
    db_session.commit()

    response = _page(user_client, project, relationship_limit=2)
    assert response.status_code == 200, response.text
    assert "Lab 0" not in response.text
    assert str(source_id) not in response.text
    assert response.json()["items"] == []


def test_page_links_omit_edges_an_embed_restriction_withholds_from_public_reads(
    user_client, db_session, project, normal_user, monkeypatch
):
    from contextlib import contextmanager

    from backend.api.ontology import entity_query

    _add_entity_with_relationships(db_session, project, relationship_count=1)
    target = db_session.exec(
        select(Entity).where(Entity.project_id == project.id, Entity.entity_type == "organization")
    ).one()
    _viewer(db_session, project, normal_user)
    db_session.commit()
    defined = define_dimension(db_session, project, "release", ["public"])
    restrict_operation(db_session, defined, "entity", target.id, "embed", "public")
    db_session.commit()

    signed_in = _page(user_client, project, relationship_limit=2)
    assert signed_in.status_code == 200, signed_in.text
    assert str(target.id) in signed_in.text

    real_get_session = entity_query.get_session

    @contextmanager
    def public_session():
        with public_disclosure(), real_get_session() as session:
            yield session

    monkeypatch.setattr(entity_query, "get_session", public_session)
    public = _page(user_client, project, relationship_limit=2)
    assert public.status_code == 200, public.text
    assert str(target.id) not in public.text
