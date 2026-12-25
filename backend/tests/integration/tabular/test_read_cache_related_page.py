"""Relationship-filtered page bytes are shared only behind their full fence."""

from __future__ import annotations

import pytest
from sqlmodel import select

from backend.api.ontology import entity_query
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.ontology.read_cache import fence
from backend.tests.api.conftest import metered_app as metered_app
from backend.tests.api.conftest import publisher as publisher
from backend.tests.api.conftest import visitor as visitor
from backend.tests.integration.ontology.test_related_entity_scan import _seed
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.guest_access import define_dimension, restrict_record
from backend.tests.support.read_cache import commit_boundary

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def computations(monkeypatch):
    calls = []
    original = entity_query.compute_entity_page

    def counted(*args, **kwargs):
        calls.append(1)
        return original(*args, **kwargs)

    monkeypatch.setattr(entity_query, "compute_entity_page", counted)
    return calls


def _params(project):
    return {
        "project_id": str(project.id),
        "entity_type": "person",
        "relationship_type": "coaches_team",
        "related_entity_type": "basketball_team",
        "related_prop": "gender:in:MALE,men",
        "order_by": "name",
        "limit": 50,
        "view": "summary",
    }


def _names(response):
    return [row["canonical_name"] for row in response.json()["items"]]


def test_repeated_related_page_and_relationship_change(
    admin_client, db_session, project, computations
):
    men, _ = _seed(db_session, project)
    commit_boundary(db_session)
    first = admin_client.get("/api/ontology/entities/page", params=_params(project))
    again = admin_client.get("/api/ontology/entities/page", params=_params(project))
    assert first.status_code == again.status_code == 200
    assert _names(first) == men
    assert again.content == first.content
    assert "etag" in first.headers
    assert computations == [1]

    person = db_session.exec(
        select(Entity).where(Entity.project_id == project.id, Entity.canonical_name == men[0])
    ).one()
    edge = db_session.exec(
        select(EntityRelationship).where(EntityRelationship.from_entity_id == person.id)
    ).one()
    db_session.delete(edge)
    db_session.commit()
    commit_boundary(db_session)
    changed = admin_client.get("/api/ontology/entities/page", params=_params(project))
    assert changed.status_code == 200
    assert _names(changed) == men[1:]
    assert changed.headers["etag"] != first.headers["etag"]
    assert computations == [1, 1]


def test_restricting_an_edge_disables_shared_page(admin_client, db_session, project, computations):
    men, _ = _seed(db_session, project)
    commit_boundary(db_session)
    before = admin_client.get("/api/ontology/entities/page", params=_params(project))
    assert _names(before) == men and "etag" in before.headers
    person = db_session.exec(
        select(Entity).where(Entity.project_id == project.id, Entity.canonical_name == men[0])
    ).one()
    edge = db_session.exec(
        select(EntityRelationship).where(EntityRelationship.from_entity_id == person.id)
    ).one()
    keys = define_dimension(db_session, project, "private-edge", ["staff"])
    restrict_record(db_session, keys, "entity_relationships", edge.id, "staff")
    db_session.commit()
    commit_boundary(db_session)
    after = admin_client.get(
        "/api/ontology/entities/page",
        params=_params(project),
        headers={"If-None-Match": before.headers["etag"]},
    )
    again = admin_client.get("/api/ontology/entities/page", params=_params(project))
    assert after.status_code == again.status_code == 200
    assert _names(after) == _names(again) == men[1:]
    assert "etag" not in after.headers and "etag" not in again.headers
    assert computations == [1, 1, 1]


def test_post_selections_do_not_share_get_or_other_selections(
    admin_client, db_session, project, computations
):
    _seed(db_session, project)
    teams = db_session.exec(
        select(Entity)
        .where(Entity.project_id == project.id, Entity.entity_type == "basketball_team")
        .order_by(Entity.canonical_name)
    ).all()
    commit_boundary(db_session)
    params = _params(project)
    full = admin_client.get("/api/ontology/entities/page", params=params)
    left = admin_client.post(
        "/api/ontology/entities/page", params=params, json={"entity_ids": [str(teams[0].id)]}
    )
    right = admin_client.post(
        "/api/ontology/entities/page", params=params, json={"entity_ids": [str(teams[1].id)]}
    )
    get_with_body = admin_client.request(
        "GET", "/api/ontology/entities/page", params=params, json={"entity_ids": [str(teams[0].id)]}
    )
    assert (
        full.status_code
        == left.status_code
        == right.status_code
        == get_with_body.status_code
        == 200
    )
    assert "etag" in full.headers
    assert "etag" not in left.headers and "etag" not in right.headers
    assert "etag" not in get_with_body.headers
    assert _names(left) and _names(right)
    assert _names(get_with_body) == _names(left)
    assert set(_names(left)).isdisjoint(_names(right))
    assert set(_names(left) + _names(right)) == set(_names(full))
    assert computations == [1, 1, 1, 1]


def test_missing_relationship_version_triggers_disables_cache(
    admin_client, db_session, project, computations, monkeypatch
):
    _seed(db_session, project)
    commit_boundary(db_session)
    original = fence.triggers_installed
    monkeypatch.setattr(
        fence,
        "triggers_installed",
        lambda session, *, relationships=False: (
            False if relationships else original(session, relationships=False)
        ),
    )
    first = admin_client.get("/api/ontology/entities/page", params=_params(project))
    second = admin_client.get("/api/ontology/entities/page", params=_params(project))
    assert first.status_code == second.status_code == 200
    assert first.content == second.content
    assert "etag" not in first.headers and "etag" not in second.headers
    assert computations == [1, 1]


@pytest.mark.parametrize("endpoint", ["source", "related"])
def test_restricting_either_endpoint_disables_shared_page(
    admin_client, db_session, project, computations, endpoint
):
    men, _ = _seed(db_session, project)
    commit_boundary(db_session)
    before = admin_client.get("/api/ontology/entities/page", params=_params(project))
    assert _names(before) == men and "etag" in before.headers
    entity = db_session.exec(
        select(Entity).where(
            Entity.project_id == project.id,
            Entity.canonical_name == (men[0] if endpoint == "source" else "Team 0"),
        )
    ).one()
    keys = define_dimension(db_session, project, f"private-{endpoint}", ["staff"])
    restrict_record(db_session, keys, "entities", entity.id, "staff")
    db_session.commit()
    commit_boundary(db_session)
    after = admin_client.get("/api/ontology/entities/page", params=_params(project))
    assert after.status_code == 200
    assert set(_names(after)) < set(men)
    assert "etag" not in after.headers
    assert computations == [1, 1]


def test_cached_page_never_overrides_different_callers_relationship_grants(
    admin_client, user_client, db_session, project, normal_user, computations
):
    from backend.core.middleware.principal_context import AccessPrincipal
    from backend.models.access.users import User
    from backend.modules.permissions import add_member
    from backend.tests.conftest import _token_for
    from backend.tests.support.guest_access import grant_principal

    men, _ = _seed(db_session, project)
    other = User(
        email="related-cache-viewer@example.test", display_name="Other", tenant_id=project.tenant_id
    )
    db_session.add(other)
    db_session.flush()
    for user in (normal_user, other):
        add_member(
            db_session,
            project_id=project.id,
            user_id=user.id,
            role="viewer",
            added_by=project.owner_id,
        )
    db_session.commit()
    commit_boundary(db_session)
    first = user_client.get("/api/ontology/entities/page", params=_params(project))
    assert first.status_code == 200 and _names(first) == men and "etag" in first.headers
    person = db_session.exec(
        select(Entity).where(Entity.project_id == project.id, Entity.canonical_name == men[0])
    ).one()
    edge = db_session.exec(
        select(EntityRelationship).where(EntityRelationship.from_entity_id == person.id)
    ).one()
    keys = define_dimension(db_session, project, "caller-grants", ["staff"])
    restrict_record(db_session, keys, "entity_relationships", edge.id, "staff")
    grant_principal(db_session, keys, AccessPrincipal("user", str(normal_user.id)), "staff")
    db_session.commit()
    commit_boundary(db_session)
    granted = user_client.get("/api/ontology/entities/page", params=_params(project))
    denied = admin_client.get(
        "/api/ontology/entities/page",
        params=_params(project),
        headers={"Authorization": f"Bearer {_token_for(other)}"},
    )
    assert granted.status_code == denied.status_code == 200
    assert _names(granted) == men
    assert _names(denied) == men[1:]
    assert "etag" not in granted.headers and "etag" not in denied.headers
    assert computations == [1, 1, 1]


def test_branch_and_main_have_separate_related_pages(
    admin_client, db_session, project, computations
):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.tests.support.main_membership import create_branch

    men, _ = _seed(db_session, project)
    team = db_session.exec(
        select(Entity).where(Entity.project_id == project.id, Entity.canonical_name == "Team 0")
    ).one()
    branch = create_branch(db_session, project, "Related draft")
    with selected_branch_scope(branch.id):
        person = Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="person",
            canonical_name="Branch Coach",
            project_branch_id=branch.id,
        )
        db_session.add(person)
        db_session.flush()
        db_session.add(
            EntityRelationship(
                project_id=project.id,
                tenant_id=project.tenant_id,
                project_branch_id=branch.id,
                from_entity_id=person.id,
                to_entity_id=team.id,
                relationship_type="coaches_team",
                review_status="accepted",
            )
        )
        db_session.commit()
    commit_boundary(db_session)
    params = _params(project)
    main = admin_client.get("/api/ontology/entities/page", params=params)
    draft = admin_client.get(
        "/api/ontology/entities/page", params=params, headers={"X-Lodge-Branch-Id": str(branch.id)}
    )
    main_again = admin_client.get("/api/ontology/entities/page", params=params)
    draft_again = admin_client.get(
        "/api/ontology/entities/page", params=params, headers={"X-Lodge-Branch-Id": str(branch.id)}
    )
    assert all(response.status_code == 200 for response in (main, draft, main_again, draft_again))
    assert _names(main) == men
    assert _names(draft) == ["Branch Coach", *men]
    assert main.content == main_again.content and draft.content == draft_again.content
    assert main.headers["etag"] != draft.headers["etag"]
    assert computations == [1, 1]


def test_public_app_stops_sharing_when_relationship_embed_access_changes(
    publisher, visitor, db_session, project, computations
):
    import base64
    import json

    from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _page, _publish
    from backend.tests.integration.tabular.test_read_cache_open_page import (
        _policy_commit_boundary,
        _private_document,
    )
    from backend.tests.support.guest_access import restrict_operation

    men, women = _seed(db_session, project)
    _private_document(db_session, project)
    person = db_session.exec(
        select(Entity).where(Entity.project_id == project.id, Entity.canonical_name == men[0])
    ).one()
    edge = db_session.exec(
        select(EntityRelationship).where(EntityRelationship.from_entity_id == person.id)
    ).one()
    team_id = edge.to_entity_id
    token = _publish(publisher, _app_workspace(publisher, project))["token"]
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    params = _params(project)
    params.pop("project_id")
    first = _page(visitor, token, **params)
    again = _page(visitor, token, **params)
    different = _page(visitor, token, **{**params, "related_prop": "gender:in:FEMALE"})
    assert first.status_code == again.status_code == 200
    assert _names(first) == men and first.content == again.content
    assert different.status_code == 200 and _names(different) == women
    assert computations == [1, 1]
    selected = base64.urlsafe_b64encode(json.dumps({"entity_ids": [str(team_id)]}).encode())
    narrowed = _page(visitor, token, **params, q=selected.decode().rstrip("="))
    assert narrowed.status_code == 200 and set(_names(narrowed)) < set(men)
    assert computations == [1, 1, 1]

    keys = define_dimension(db_session, project, "public-embed", ["staff"])
    restrict_operation(db_session, keys, "relationship", edge.id, "embed", "staff")
    db_session.commit()
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    restricted = _page(visitor, token, **params)
    assert restricted.status_code == 200
    assert _names(restricted) == men[1:]
    assert computations == [1, 1, 1, 1]


def test_related_property_change_invalidates_page(admin_client, db_session, project, computations):
    from backend.modules.ontology.property_values.service import sync_entity_property_values

    men, _ = _seed(db_session, project)
    commit_boundary(db_session)
    before = admin_client.get("/api/ontology/entities/page", params=_params(project))
    assert _names(before) == men and "etag" in before.headers
    team = db_session.exec(
        select(Entity).where(Entity.project_id == project.id, Entity.canonical_name == "Team 0")
    ).one()
    team.properties = {**team.properties, "gender": "FEMALE"}
    db_session.add(team)
    db_session.commit()
    sync_entity_property_values(db_session, team)
    db_session.commit()
    commit_boundary(db_session)
    after = admin_client.get("/api/ontology/entities/page", params=_params(project))
    again = admin_client.get("/api/ontology/entities/page", params=_params(project))
    assert after.status_code == again.status_code == 200
    assert set(_names(after)) < set(men)
    assert after.headers["etag"] != before.headers["etag"]
    assert after.content == again.content
    assert computations == [1, 1]


def test_concurrent_related_page_misses_share_the_compute(
    admin_client, db_session, project, monkeypatch
):
    from concurrent.futures import ThreadPoolExecutor

    from backend.tests.integration.tabular.test_read_cache_page_singleflight import _block_first_page

    _seed(db_session, project)
    commit_boundary(db_session)
    started, waiting, release, calls = _block_first_page(monkeypatch)
    params = _params(project)
    with ThreadPoolExecutor(max_workers=2) as pool:
        first = pool.submit(admin_client.get, "/api/ontology/entities/page", params=params)
        try:
            assert started.wait(10)
            second = pool.submit(admin_client.get, "/api/ontology/entities/page", params=params)
            assert waiting.wait(10)
        finally:
            release.set()
        one, two = first.result(), second.result()
    assert one.status_code == two.status_code == 200
    assert one.content == two.content
    assert len(calls) == 1


def test_unrelated_private_document_allows_open_related_page_cache(
    admin_client, db_session, project, computations
):
    from backend.tests.integration.tabular.test_read_cache_open_page import (
        _policy_commit_boundary,
        _private_document,
    )

    _seed(db_session, project)
    _private_document(db_session, project)
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    first = admin_client.get("/api/ontology/entities/page", params=_params(project))
    second = admin_client.get("/api/ontology/entities/page", params=_params(project))
    assert first.status_code == second.status_code == 200
    assert first.content == second.content
    assert "etag" in first.headers and "etag" in second.headers
    assert computations == [1]
