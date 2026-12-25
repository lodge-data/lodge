"""The shared related-page proof fails closed on bundle and project access."""

import pytest

from backend.tests.integration.apps.test_publication_source_projects import hosted_app as hosted_app
from backend.tests.integration.apps.test_publication_source_projects import world as world
from backend.tests.integration.tabular.test_read_cache_related_page import computations as computations
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def test_related_fence_rejects_restricted_or_unresolved_bundle_slots(owner_engine, access_fixture):
    import uuid

    from sqlalchemy import text
    from sqlmodel import Session

    from backend.core.middleware.principal_context import principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.modules.permissions.data_access.store import intern_requirements
    from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
    from backend.tests.integration.access.test_bundled_relationship_access import Source, _entity

    fixture = access_fixture
    with Session(owner_engine) as session:
        source, target = _entity(fixture, "person", "Coach"), _entity(fixture, "team", "Team")
        session.add_all([source, target])
        session.flush()
        bundle = Source(session, fixture)
        key = bundle.bundle(session, source.id, [(uuid.uuid4(), target.id)])
        requirement = intern_requirements(
            session,
            fixture.project,
            AccessRequirements(
                frozenset({ScopeRequirement(fixture.dimension, frozenset({fixture.first}))})
            ),
        )
        session.commit()

    def fences():
        with (
            tenant_scope(fixture.tenant),
            principal_scope(fixture.principal),
            Session(owner_engine) as session,
        ):
            return session.execute(
                text("SELECT lodge_open_entity_page_fence(:p), "
                     "lodge_open_related_entity_page_fence(:p)"),
                {"p": fixture.project},
            ).one()

    assert all(fences())
    # Simulate stale access stamps independently from the policy sources checked
    # by the existing open-page proof. This proves the related fence itself is
    # responsible for rejecting every restricted or unresolved bundle shape.
    for field, value in (
        ("access_tuple_id", requirement),
        ("access_tuple_ids", [uuid.uuid4()]),
        ("access_resolved", False),
    ):
        with Session(owner_engine) as session:
            session.execute(text("ALTER TABLE tabular_relationship_bundles DISABLE TRIGGER USER"))
            session.execute(
                text(f"UPDATE tabular_relationship_bundles SET {field}=:value WHERE row_key=:key"),
                {"value": value, "key": key},
            )
            session.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))
            session.execute(text("ALTER TABLE tabular_relationship_bundles ENABLE TRIGGER USER"))
            session.commit()
        ordinary, related = fences()
        assert ordinary is not None and related is None
        with Session(owner_engine) as session:
            session.execute(text("ALTER TABLE tabular_relationship_bundles DISABLE TRIGGER USER"))
            session.execute(
                text("UPDATE tabular_relationship_bundles SET access_tuple_id=NULL, "
                     "access_tuple_ids=NULL, access_resolved=true WHERE row_key=:key"),
                {"key": key},
            )
            session.execute(text("ALTER TABLE tabular_relationship_bundles ENABLE TRIGGER USER"))
            session.commit()
    assert all(fences())


def test_related_fence_denies_same_tenant_without_project_read(
    engine, owner_engine, access_fixture
):
    import uuid

    from sqlalchemy import text
    from sqlmodel import Session

    from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.models.access.users import User

    fixture = access_fixture
    with Session(owner_engine) as session:
        outsider = User(
            tenant_id=fixture.tenant,
            email=f"outside-{uuid.uuid4().hex}@example.test",
            display_name="Outside project",
        )
        session.add(outsider)
        session.commit()
        outsider_id = outsider.id
    try:
        with (
            tenant_scope(fixture.tenant),
            principal_scope(AccessPrincipal("user", str(outsider_id))),
            Session(engine) as session,
        ):
            assert session.scalar(
                text("SELECT lodge_open_related_entity_page_fence(:p)"), {"p": fixture.project}
            ) is None
        # A stale receipt from a different tenant is not visible under the
        # project-read policy and must not authorize the proof either.
        with Session(owner_engine) as session:
            session.execute(
                text("INSERT INTO principal_readable_projects "
                     "(tenant_id, principal_kind, principal_id, project_id) "
                     "VALUES (:t, 'user', :u, :p)"),
                {"t": uuid.uuid4(), "u": str(outsider_id), "p": fixture.project},
            )
            session.commit()
        with (
            tenant_scope(fixture.tenant),
            principal_scope(AccessPrincipal("user", str(outsider_id))),
            Session(engine) as session,
        ):
            assert session.scalar(
                text("SELECT lodge_open_related_entity_page_fence(:p)"), {"p": fixture.project}
            ) is None
    finally:
        with Session(owner_engine) as session:
            session.execute(
                text("DELETE FROM principal_readable_projects WHERE principal_id=:u"),
                {"u": str(outsider_id)},
            )
            session.execute(text("DELETE FROM users WHERE id=:id"), {"id": outsider_id})
            session.commit()



def test_related_fence_follows_publication_source_approval(engine, owner_engine, world, hosted_app):
    from sqlalchemy import text
    from sqlmodel import Session

    from backend.core.middleware.principal_context import principal_scope
    from backend.core.middleware.tenant_context import tenant_scope
    from backend.tests.integration.apps.test_publication_source_projects import _viewer
    from backend.tests.support.publication_sources import declare

    def fence():
        with tenant_scope(world.tenant), principal_scope(_viewer(hosted_app)), Session(engine) as s:
            return s.scalar(
                text("SELECT lodge_open_related_entity_page_fence(:p)"), {"p": hosted_app.source}
            )

    assert fence() is None
    approval = declare(owner_engine, world, hosted_app, hosted_app.source)
    assert fence() is not None
    with owner_engine.begin() as connection:
        connection.execute(
            text("UPDATE publication_source_projects SET status='revoked', approved_at=NULL, "
                 "revoked_at=now() WHERE id=:id"),
            {"id": approval},
        )
    assert fence() is None


@pytest.mark.usefixtures("async_redis")
def test_cached_related_page_stops_sharing_when_a_bundle_slot_is_restricted(
    admin_client, db_session, project, computations
):
    import uuid
    from types import SimpleNamespace

    from sqlalchemy import text
    from sqlmodel import select

    from backend.models.knowledge.entities import Entity
    from backend.tests.integration.access.test_bundled_relationship_access import Source
    from backend.tests.integration.tabular.test_read_cache_open_page import (
        _policy_commit_boundary,
        _private_document,
    )
    from backend.tests.integration.tabular.test_read_cache_related_page import _params
    from backend.tests.integration.ontology.test_related_entity_scan import _seed
    from backend.tests.support.owner_privileges import schema_owner
    from backend.tests.support.read_cache import commit_boundary

    men, _ = _seed(db_session, project)
    source = db_session.exec(
        select(Entity).where(Entity.project_id == project.id, Entity.canonical_name == men[0])
    ).one()
    target = db_session.exec(
        select(Entity).where(Entity.project_id == project.id, Entity.canonical_name == "Team 0")
    ).one()
    bundle = Source(db_session, SimpleNamespace(project=project.id, tenant=project.tenant_id))
    key = bundle.bundle(db_session, source.id, [(uuid.uuid4(), target.id)])
    _private_document(db_session, project)
    db_session.commit()
    commit_boundary(db_session)
    _policy_commit_boundary(db_session)
    first = admin_client.get("/api/ontology/entities/page", params=_params(project))
    again = admin_client.get("/api/ontology/entities/page", params=_params(project))
    assert first.status_code == again.status_code == 200
    assert "etag" in first.headers and computations == [1]

    with schema_owner(db_session):
        db_session.execute(text("ALTER TABLE tabular_relationship_bundles DISABLE TRIGGER USER"))
        db_session.execute(
            text(
                "UPDATE tabular_relationship_bundles SET access_tuple_ids=:value WHERE row_key=:key"
            ),
            {"value": [uuid.uuid4()], "key": key},
        )
        db_session.execute(text("ALTER TABLE tabular_relationship_bundles ENABLE TRIGGER USER"))
    db_session.commit()
    commit_boundary(db_session)
    restricted = admin_client.get("/api/ontology/entities/page", params=_params(project))
    assert restricted.status_code == 200
    assert "etag" not in restricted.headers
    assert computations == [1, 1]

    with schema_owner(db_session):
        db_session.execute(text("ALTER TABLE tabular_relationship_bundles DISABLE TRIGGER USER"))
        db_session.execute(
            text(
                "UPDATE tabular_relationship_bundles SET access_tuple_ids=NULL WHERE row_key=:key"
            ),
            {"key": key},
        )
        db_session.execute(text("ALTER TABLE tabular_relationship_bundles ENABLE TRIGGER USER"))
        db_session.execute(
            text("CREATE POLICY test_new_bundle_policy ON tabular_relationship_bundles "
                 "AS RESTRICTIVE FOR SELECT USING (false)")
        )
    policy_changed = admin_client.get("/api/ontology/entities/page", params=_params(project))
    assert policy_changed.status_code == 200
    assert "etag" not in policy_changed.headers
    assert computations == [1, 1, 1]
