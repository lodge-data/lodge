"""Relationship pages are refreshed only under their complete access fence."""

import pytest
from sqlmodel import select

from backend.api.ontology import page_distributed_flight, read_cache_refresh
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.ontology.read_cache import fence as cache_fence
from backend.modules.ontology.read_cache import store
from backend.modules.ontology.read_cache.recorder import SYSTEM_ACTOR
from backend.tests.integration.tabular.test_read_cache_open_page import (
    _policy_commit_boundary,
    _private_document,
)
from backend.tests.integration.tabular.test_read_cache_related_page import _names, _params
from backend.tests.integration.ontology.test_related_entity_scan import _seed
from backend.tests.support.guest_access import define_dimension, owner_role, restrict_record
from backend.tests.support.read_cache import commit_boundary

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def _spec():
    (spec,) = store.recent_specs(within_seconds=3_600, limit=50)
    return spec


def _first_edge(session, project, name):
    person = session.exec(
        select(Entity).where(Entity.project_id == project.id, Entity.canonical_name == name)
    ).one()
    return session.exec(
        select(EntityRelationship).where(EntityRelationship.from_entity_id == person.id)
    ).one()


def test_changed_related_page_is_refreshed_with_an_unrelated_private_document(
    admin_client, db_session, project, monkeypatch
):
    names, _ = _seed(db_session, project)
    _private_document(db_session, project)
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    params = _params(project)
    first = admin_client.get("/api/ontology/entities/page", params=params)
    assert first.status_code == 200 and _names(first) == names
    spec = _spec()
    assert spec["request"]["relationship_type"] == "coaches_team"
    assert spec["request"]["related_prop"] == ["gender:in:MALE,men"]
    db_session.delete(_first_edge(db_session, project, names[0]))
    db_session.commit()
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    monkeypatch.setattr(read_cache_refresh, "host_busy", lambda _: False)
    monkeypatch.setattr(read_cache_refresh, "project_is_quiet", lambda *_: True)

    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("guest", SYSTEM_ACTOR, viewer_project_id=project.id)),
    ):
        assert read_cache_refresh.refresh_project(db_session, project.id, [spec]) == {
            read_cache_refresh.REFRESHED: 1
        }
    refreshed = admin_client.get("/api/ontology/entities/page", params=params)
    assert refreshed.status_code == 200 and _names(refreshed) == names[1:]
    assert refreshed.headers["etag"] != first.headers["etag"]
    monkeypatch.setattr(read_cache_refresh.settings, "read_cache_enabled", False)
    computed = admin_client.get("/api/ontology/entities/page", params=params)
    assert refreshed.content == computed.content


def test_refresh_drops_page_after_relationship_becomes_restricted(
    admin_client, db_session, project, monkeypatch
):
    names, _ = _seed(db_session, project)
    commit_boundary(db_session)
    assert (
        admin_client.get("/api/ontology/entities/page", params=_params(project)).status_code == 200
    )
    spec = _spec()
    edge = _first_edge(db_session, project, names[0])
    keys = define_dimension(db_session, project, "private-edge-refresh", ["staff"])
    restrict_record(db_session, keys, "entity_relationships", edge.id, "staff")
    db_session.commit()
    commit_boundary(db_session)
    monkeypatch.setattr(read_cache_refresh, "host_busy", lambda _: False)
    monkeypatch.setattr(read_cache_refresh, "project_is_quiet", lambda *_: True)

    assert read_cache_refresh.refresh_project(db_session, project.id, [spec]) == {
        read_cache_refresh.DROPPED: 1
    }
    result = admin_client.get("/api/ontology/entities/page", params=_params(project))
    assert result.status_code == 200 and _names(result) == names[1:]
    assert "etag" not in result.headers


def test_refresh_drops_page_without_relationship_version_triggers(
    admin_client, db_session, project, monkeypatch
):
    names, _ = _seed(db_session, project)
    commit_boundary(db_session)
    admin_client.get("/api/ontology/entities/page", params=_params(project))
    spec = _spec()
    db_session.delete(_first_edge(db_session, project, names[0]))
    db_session.commit()
    commit_boundary(db_session)
    original = cache_fence.triggers_installed
    monkeypatch.setattr(
        cache_fence,
        "triggers_installed",
        lambda session, *, relationships=False: (
            False if relationships else original(session, relationships=False)
        ),
    )
    assert read_cache_refresh.refresh_one(db_session, spec) == read_cache_refresh.DROPPED
    assert store.read_entry(spec["identity"], spec["fence"]) is None


def test_busy_related_refresh_skips_without_computing(
    admin_client, db_session, project, monkeypatch
):
    names, _ = _seed(db_session, project)
    commit_boundary(db_session)
    admin_client.get("/api/ontology/entities/page", params=_params(project))
    spec = _spec()
    db_session.delete(_first_edge(db_session, project, names[0]))
    db_session.commit()
    commit_boundary(db_session)
    monkeypatch.setattr(read_cache_refresh, "host_busy", lambda _: False)
    monkeypatch.setattr(read_cache_refresh, "project_is_quiet", lambda *_: True)
    lease = page_distributed_flight.claim("related-page-refresh", "0")
    assert lease is not None and lease.token is not None
    monkeypatch.setattr(
        read_cache_refresh, "read_fence", lambda *_a, **_kw: pytest.fail("busy refresh read the DB")
    )
    try:
        assert read_cache_refresh.refresh_project(db_session, project.id, [spec]) == {
            read_cache_refresh.SKIPPED: 1
        }
        response = admin_client.get("/api/ontology/entities/page", params=_params(project))
        assert response.status_code == 200 and _names(response) == names[1:]
    finally:
        page_distributed_flight.release(lease)


def test_policy_change_during_related_refresh_never_publishes(
    admin_client, db_session, project, monkeypatch
):
    from sqlalchemy import text

    names, _ = _seed(db_session, project)
    keys, _ = _private_document(db_session, project)
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    admin_client.get("/api/ontology/entities/page", params=_params(project))
    spec = _spec()
    edge_id = _first_edge(db_session, project, names[0]).id
    db_session.add(
        Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="person",
            canonical_name="New person",
        )
    )
    db_session.flush()
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    original = read_cache_refresh.compute_entity_page

    def change_policy(session, query, **kwargs):
        result = original(session, query, **kwargs)
        restrict_record(session, keys, "entity_relationships", edge_id, "staff")
        session.execute(text("SET ROLE NONE"))
        return result

    monkeypatch.setattr(read_cache_refresh, "compute_entity_page", change_policy)
    with owner_role(db_session):
        assert read_cache_refresh.refresh_one(db_session, spec) == read_cache_refresh.SKIPPED
    assert store.read_entry(spec["identity"], spec["fence"]) is not None


def test_refresh_drops_scoped_page_if_database_proof_is_unavailable(
    admin_client, db_session, owner_engine, project
):
    from sqlalchemy import text

    _seed(db_session, project)
    _private_document(db_session, project)
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    admin_client.get("/api/ontology/entities/page", params=_params(project))
    spec = _spec()
    db_session.add(
        Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="person",
            canonical_name="New person",
        )
    )
    db_session.flush()
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "ALTER FUNCTION public.lodge_open_related_entity_page_fence(uuid) "
                "RENAME TO lodge_open_related_entity_page_fence_hidden"
            )
        )
    try:
        with owner_role(db_session):
            assert read_cache_refresh.refresh_one(db_session, spec) == read_cache_refresh.DROPPED
        assert store.read_entry(spec["identity"], spec["fence"]) is None
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text(
                    "ALTER FUNCTION public.lodge_open_related_entity_page_fence_hidden(uuid) "
                    "RENAME TO lodge_open_related_entity_page_fence"
                )
            )
