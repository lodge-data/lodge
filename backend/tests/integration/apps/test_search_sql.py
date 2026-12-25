"""Live catalog search preserves full pages, metadata and private admission."""

import uuid

import pytest

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.modules.search.service import SearchFilters, query
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration


def test_search_sql_native_smoke(db_session, project, admin_user):
    row = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        canonical_name="HG Grounds - people",
        entity_type="Person",
    )
    db_session.add(row)
    db_session.commit()
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        result = query(
            db_session,
            q="HG",
            user_id=admin_user.id,
            is_admin=True,
            tenant_id=project.tenant_id,
            filters=SearchFilters(project_ids=(str(project.id),)),
        )
    assert result.total == 1
    assert result.hits[0].id == str(row.id)
    assert result.hits[0].name == row.canonical_name
    assert result.facets["kind"] == [("entity", 1)]


def test_live_grant_revocation_and_scope_change_remove_hits_and_facets(
    engine, owner_engine, access_fixture
):
    from sqlalchemy import text
    from sqlmodel import Session

    from backend.modules.permissions.data_access.store import (
        intern_requirements,
        replace_principal_grants,
    )
    from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement

    f = access_fixture
    source = uuid.uuid4()
    ids = []
    with Session(owner_engine) as session:
        for key in (f.first, f.second):
            row = Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                canonical_name="Matching classified",
                entity_type="Person",
            )
            session.add(row)
            session.flush()
            floor = intern_requirements(
                session,
                f.project,
                AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({key}))})),
            )
            session.execute(
                text("UPDATE entities SET own_access_tuple_id=:floor WHERE id=:id"),
                {"floor": floor, "id": row.id},
            )
            ids.append(row.id)
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=source,
            key_ids=[f.first],
        )
        session.commit()

    def results(tenant, principal):
        with tenant_scope(tenant), principal_scope(principal), Session(engine) as session:
            return query(
                session,
                q="matching",
                user_id=uuid.UUID(f.principal.principal_id),
                filters=SearchFilters(project_ids=(str(f.project),)),
                tenant_id=tenant,
            )

    visible = results(f.tenant, f.principal)
    assert visible.total == 1
    assert {hit.id for hit in visible.hits} == {str(ids[0])}
    assert visible.facets["kind"] == [("entity", 1)]
    assert results(uuid.uuid4(), f.principal).total == 0
    with Session(owner_engine) as session:
        replace_principal_grants(
            session, f.project, f.principal, source_kind="direct", source_id=source
        )
        session.commit()
    revoked = results(f.tenant, f.principal)
    assert revoked.total == 0
    assert revoked.hits == ()
    assert all(not buckets for buckets in revoked.facets.values())
