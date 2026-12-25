"""Projected pages can be shared only while every page input is open."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.api.ontology import entity_page_compute, read_cache_refresh
from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.knowledge.entity_profiles import EntityProfile
from backend.modules.ontology.entity_visibility import EntityVisibility
from backend.modules.ontology.read_cache import store
from backend.modules.permissions import add_member
from backend.tests.api.conftest import metered_app as metered_app
from backend.tests.api.conftest import publisher as publisher
from backend.tests.api.conftest import visitor as visitor
from backend.tests.integration.tabular.test_read_cache_page import _get, _names, _seed
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.guest_access import (
    define_dimension,
    owner_role,
    restrict_entity,
    restrict_operation,
    restrict_record,
)
from backend.tests.support.protected_values import protect_property
from backend.tests.support.read_cache import commit_boundary

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture
def computations(monkeypatch):
    calls = []
    original = EntityVisibility.page

    def counted(self: EntityVisibility, **kwargs: Any):
        calls.append("page")
        return original(self, **kwargs)

    monkeypatch.setattr(EntityVisibility, "page", counted)
    return calls


def _private_document(session, project):
    keys = define_dimension(session, project, "private_doc", ["staff"])
    document = Document(
        project_id=project.id,
        tenant_id=project.tenant_id,
        title="Private",
        source_path="private.txt",
    )
    session.add(document)
    session.flush()
    document_id = document.id
    restrict_record(session, keys, "documents", document_id, "staff")
    session.commit()
    commit_boundary(session)
    _policy_commit_boundary(session)
    return keys, document_id


def _policy_commit_boundary(session):
    # Test sessions share one outer transaction; emulate a prior committed
    # policy transaction just as commit_boundary does for the data journal.
    with owner_role(session):
        session.execute(
            text(
                "UPDATE lodge_private.network_analysis_changes SET xact_id = -id "
                "WHERE xact_id = (pg_current_xact_id()::text)::bigint"
            )
        )


def test_page_with_unrelated_private_document_is_shared_but_project_access_is_checked(
    admin_client, user_client, db_session, project, normal_user, computations
):
    _seed(db_session, project)
    _private_document(db_session, project)
    second_viewer = User(
        email="second-cache-viewer@example.test", display_name="Second", tenant_id=project.tenant_id
    )
    db_session.add(second_viewer)
    db_session.flush()
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    add_member(
        db_session,
        project_id=project.id,
        user_id=second_viewer.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)

    first = _get(user_client, project)
    again = _get(user_client, project)
    other = _get(admin_client, project, as_user=second_viewer)
    assert first.status_code == again.status_code == other.status_code == 200
    assert first.content == again.content == other.content
    assert "etag" in first.headers
    assert computations == ["page"]

    # A project non-member must not receive cached bytes.
    from backend.tests.conftest import _token_for

    outsider = User(
        email="cache-outsider@example.test", display_name="Outside", tenant_id=project.tenant_id
    )
    db_session.add(outsider)
    db_session.commit()
    refused = admin_client.get(
        "/api/ontology/entities/page",
        params={"project_id": str(project.id), "fields": ["rating", "position"]},
        headers={"Authorization": f"Bearer {_token_for(outsider)}"},
    )
    assert refused.status_code in {403, 404}


@pytest.mark.parametrize("restriction", ["record", "field", "operation"])
def test_restriction_after_cached_page_stops_shared_response(
    user_client, db_session, project, normal_user, computations, restriction
):
    people = _seed(db_session, project)
    _private_document(db_session, project)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    before = _get(user_client, project)
    assert "Ada" in _names(before) and "etag" in before.headers
    keys = define_dimension(db_session, project, "sensitive", ["staff"])
    if restriction == "record":
        restrict_entity(db_session, keys, people["Ada"].id, "staff")
    elif restriction == "field":
        protect_property(db_session, keys, people["Ada"].id, "rating", "staff")
    else:
        restrict_operation(db_session, keys, "entity", people["Ada"].id, "embed", "staff")
    db_session.commit()
    commit_boundary(db_session)
    after = _get(user_client, project)
    assert "etag" not in after.headers
    if restriction == "record":
        assert "Ada" not in _names(after)
    if restriction == "field":
        assert all(row["properties"].get("rating") != 0.91 for row in after.json()["items"])
    assert computations == ["page", "page"]


def test_search_and_source_document_queries_do_not_use_open_page_fence(
    admin_client, db_session, project, computations
):
    _seed(db_session, project)
    _, document_id = _private_document(db_session, project)
    for options in ({"search": "Ada"}, {"source_document_id": str(document_id)}):
        first = _get(admin_client, project, **options)
        second = _get(admin_client, project, **options)
        assert "etag" not in first.headers and "etag" not in second.headers
    assert computations == ["page"] * 4


def test_public_app_reuses_open_page_and_stops_after_embed_restriction(
    publisher, visitor, db_session, project, computations
):
    import base64
    import json

    from backend.tests.api.modeling.test_public_app_serving import _app_workspace, _page, _publish

    people = _seed(db_session, project)
    keys, _ = _private_document(db_session, project)
    link = _publish(publisher, _app_workspace(publisher, project))["token"]
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    first = _page(visitor, link, entity_type="player")
    second = _page(visitor, link, entity_type="player", ignored_nonce="different")
    assert first.status_code == second.status_code == 200
    assert first.content == second.content
    assert "Ada" in _names(first)
    assert computations == ["page"]
    foreign = _page(visitor, link, entity_type="player", project_id=str(uuid.uuid4()))
    assert foreign.status_code == 404
    assert computations == ["page"]
    selection = (
        base64.urlsafe_b64encode(json.dumps({"entity_ids": []}).encode()).decode().rstrip("=")
    )
    invalid = _page(visitor, link, entity_type="player", q=selection)
    assert invalid.status_code == 422
    assert computations == ["page"]

    restrict_operation(db_session, keys, "entity", people["Ada"].id, "embed", "staff")
    db_session.commit()
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    restricted = _page(visitor, link, entity_type="player")
    assert restricted.status_code == 200
    assert "Ada" not in _names(restricted)
    assert computations == ["page", "page"]


def test_a_private_profile_disables_shared_pages(admin_client, db_session, project, computations):
    people = _seed(db_session, project)
    keys, _ = _private_document(db_session, project)
    profile = EntityProfile(
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_id=people["Ada"].id,
        display_name="Private name",
        source_fingerprint="f" * 64,
    )
    db_session.add(profile)
    db_session.flush()
    restrict_record(db_session, keys, "entity_profiles", profile.id, "staff")
    db_session.commit()
    commit_boundary(db_session)
    first = _get(admin_client, project)
    second = _get(admin_client, project)
    assert "etag" not in first.headers and "etag" not in second.headers
    assert computations == ["page", "page"]


def test_missing_policy_clock_trigger_fails_closed(admin_client, db_session, project, computations):
    _seed(db_session, project)
    _private_document(db_session, project)
    db_session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
    with owner_role(db_session):
        assert (
            db_session.execute(
                text("SELECT lodge_open_entity_page_fence(:p)"), {"p": project.id}
            ).scalar_one()
            is not None
        )
        db_session.execute(
            text("ALTER TABLE access_rules DISABLE TRIGGER lodge_network_analysis_update")
        )
        assert (
            db_session.execute(
                text("SELECT lodge_open_entity_page_fence(:p)"), {"p": project.id}
            ).scalar_one()
            is None
        )
    first = _get(admin_client, project)
    second = _get(admin_client, project)
    assert "etag" not in first.headers and "etag" not in second.headers
    assert computations == ["page", "page"]
    db_session.rollback()


def test_open_page_proof_requires_the_current_tenant_and_a_principal(engine, access_fixture):
    fixture = access_fixture

    def check(tenant, principal):
        with tenant_scope(tenant), principal_scope(principal), Session(engine) as session:
            return session.execute(
                text("SELECT lodge_open_entity_page_fence(:p)"), {"p": fixture.project}
            ).scalar_one()

    assert check(fixture.tenant, fixture.principal) is not None
    assert check(fixture.tenant, None) is None
    assert check(uuid.uuid4(), fixture.principal) is None


def test_policy_clock_changes_even_when_policy_is_open_again(
    admin_client, db_session, project, computations
):
    _seed(db_session, project)
    keys, _ = _private_document(db_session, project)
    first = _get(admin_client, project)
    assert "etag" in first.headers
    with owner_role(db_session):
        before = db_session.execute(
            text("SELECT lodge_open_entity_page_fence(:p)"), {"p": project.id}
        ).scalar_one()
    assert before is not None
    restrict_operation(
        db_session, keys, "entity", next(iter(_seed_ids(db_session, project))), "embed", "staff"
    )
    db_session.commit()
    _policy_commit_boundary(db_session)
    # Remove the operation contribution; the final policy is open again but
    # cached bytes from before the intervening policy change must not match.
    with owner_role(db_session):
        db_session.execute(
            text("DELETE FROM lodge_private.operation_rule_contributions WHERE project_id=:p"),
            {"p": project.id},
        )
    db_session.commit()
    _policy_commit_boundary(db_session)
    with owner_role(db_session):
        after = db_session.execute(
            text("SELECT lodge_open_entity_page_fence(:p)"), {"p": project.id}
        ).scalar_one()
    assert after is not None and after != before
    next_read = _get(admin_client, project)
    assert next_read.content == first.content
    assert next_read.headers["etag"] != first.headers["etag"]
    assert computations == ["page", "page"]


def test_open_page_refreshes_before_the_next_reader(
    user_client, db_session, project, normal_user, computations
):
    from backend.tests.integration.tabular.test_read_cache_refresh import _change_data, _specs

    _seed(db_session, project)
    _private_document(db_session, project)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    first = _get(user_client, project)
    _change_data(db_session, project)
    _policy_commit_boundary(db_session)
    with owner_role(db_session):
        outcome = read_cache_refresh.refresh_one(db_session, _specs()[0])
    refreshed = _get(user_client, project)
    assert outcome == read_cache_refresh.REFRESHED
    assert "Newcomer" in _names(refreshed)
    assert refreshed.headers["etag"] != first.headers["etag"]
    assert computations == ["page", "page"]


def test_refresh_does_not_publish_when_policy_changes_during_computation(
    user_client, db_session, project, normal_user, monkeypatch
):
    from backend.tests.integration.tabular.test_read_cache_refresh import _change_data, _specs

    people = _seed(db_session, project)
    keys, _ = _private_document(db_session, project)
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    _get(user_client, project)
    _change_data(db_session, project)
    _policy_commit_boundary(db_session)
    spec = _specs()[0]
    original = entity_page_compute.compute_entity_page

    def changing_policy(session, query, **kwargs):
        result = original(session, query, **kwargs)
        restrict_operation(session, keys, "entity", people["Ada"].id, "embed", "staff")
        # The test helper restores the runtime role; this call emulates the
        # system worker, which keeps its privileged session until it exits.
        session.execute(text("SET ROLE NONE"))
        return result

    monkeypatch.setattr(read_cache_refresh, "compute_entity_page", changing_policy)
    with owner_role(db_session):
        outcome = read_cache_refresh.refresh_one(db_session, spec)
    assert outcome == read_cache_refresh.SKIPPED
    assert store.read_entry(spec["identity"], spec["fence"]) is not None


def _seed_ids(session, project):
    return (
        session.execute(text("SELECT id FROM entities WHERE project_id=:p"), {"p": project.id})
        .scalars()
        .all()
    )
