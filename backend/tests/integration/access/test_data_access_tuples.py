"""Exercise access decisions and revocation with the real non-owner database role."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.db.app_role import provision_app_role
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
    visible_tuple_ids,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture
from backend.tests.support.test_database import RUNTIME_ROLE


def _requirement(
    fixture: AccessFixture, *keys: uuid.UUID, marked: bool = False
) -> AccessRequirements:
    return AccessRequirements(
        frozenset({ScopeRequirement(fixture.dimension, frozenset(keys))}),
        frozenset({fixture.marking}) if marked else frozenset(),
    )


def _visible(engine: Engine, fixture: AccessFixture) -> frozenset[uuid.UUID]:
    with (
        tenant_scope(fixture.tenant),
        principal_scope(fixture.principal),
        Session(engine) as session,
    ):
        return visible_tuple_ids(session)


@pytest.mark.parametrize("access_fixture", ["legacy"], indirect=True)
def test_legacy_project_grants_keep_working_under_a_users_home_tenant(
    engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with Session(owner_engine) as session:
        tuple_id = intern_requirements(session, f.project, _requirement(f, f.first))
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=uuid.uuid4(),
            key_ids=[f.first],
        )
        session.commit()
    with tenant_scope(uuid.uuid4()), principal_scope(f.principal), Session(engine) as session:
        assert visible_tuple_ids(session) == {tuple_id}


def test_materialized_scope_markings_and_revocation(
    engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    source = uuid.uuid4()
    with Session(owner_engine) as session:
        plain = intern_requirements(session, f.project, _requirement(f, f.first))
        marked = intern_requirements(session, f.project, _requirement(f, f.first, marked=True))
        unresolved = intern_requirements(session, f.project, _requirement(f))
        session.commit()
    assert _visible(engine, f) == frozenset()
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=source,
            key_ids=[f.first],
        )
        session.commit()
    assert _visible(engine, f) == {plain}
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=source,
            key_ids=[f.first, f.marking],
        )
        session.commit()
    assert _visible(engine, f) == {plain, marked}
    assert unresolved not in _visible(engine, f)
    with Session(owner_engine) as session:
        replace_principal_grants(
            session, f.project, f.principal, source_kind="direct", source_id=source
        )
        session.commit()
    assert not _visible(engine, f)


def test_grants_before_tuple_creation_and_independent_same_dimension_inputs(
    engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=uuid.uuid4(),
            key_ids=[f.first],
        )
        combined = AccessRequirements(
            _requirement(f, f.first).scopes | _requirement(f, f.second).scopes
        )
        combined_id = intern_requirements(session, f.project, combined)
        alternative_id = intern_requirements(session, f.project, _requirement(f, f.first, f.second))
        session.commit()
    assert _visible(engine, f) == {alternative_id}
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="group",
            source_id=uuid.uuid4(),
            dimension_ids=[f.dimension],
        )
        session.commit()
    assert _visible(engine, f) == {alternative_id, combined_id}


def test_visibility_is_private_to_the_exact_tenant_and_principal(
    engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with Session(owner_engine) as session:
        intern_requirements(session, f.project, _requirement(f, f.first))
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=uuid.uuid4(),
            key_ids=[f.first],
        )
        session.commit()
    assert _visible(engine, f)
    for tenant, principal in (
        (f.tenant, None),
        (None, f.principal),
        (uuid.uuid4(), f.principal),
        (f.tenant, AccessPrincipal("user", str(uuid.uuid4()))),
        (f.tenant, AccessPrincipal("service_account", f.principal.principal_id)),
    ):
        with tenant_scope(tenant), principal_scope(principal), Session(engine) as session:
            assert not visible_tuple_ids(session)


def test_runtime_cannot_manufacture_visibility_even_after_role_reprovisioning(
    engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with Session(owner_engine) as session:
        tuple_id = intern_requirements(session, f.project, _requirement(f, f.first))
        session.commit()
    provision_app_role(owner_engine, RUNTIME_ROLE)
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        with pytest.raises(DBAPIError):
            session.execute(
                text(
                    "INSERT INTO principal_visible_tuples "
                    "(tenant_id, project_id, principal_kind, principal_id, tuple_id) "
                    "VALUES (:tenant, :project, 'user', :principal, :tuple)"
                ),
                {
                    "tenant": f.tenant,
                    "project": f.project,
                    "principal": f.principal.principal_id,
                    "tuple": tuple_id,
                },
            )
        session.rollback()
        with pytest.raises(DBAPIError):
            intern_requirements(session, f.project, _requirement(f, f.second))
        session.rollback()
    assert not _visible(engine, f)


def test_tuple_interning_is_canonical_and_immutable(
    owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with Session(owner_engine) as session:
        assert intern_requirements(session, f.project, AccessRequirements()) is None
        first = intern_requirements(session, f.project, _requirement(f, f.first, f.second))
        assert intern_requirements(session, f.project, _requirement(f, f.second, f.first)) == first
        session.commit()
        with pytest.raises(DBAPIError, match="immutable"):
            session.execute(
                text("UPDATE access_tuples SET scope_requirements = '[]'::jsonb WHERE id = :id"),
                {"id": first},
            )
        session.rollback()
        with pytest.raises(DBAPIError):
            intern_requirements(session, f.project, _requirement(f, uuid.uuid4()))
        session.rollback()


def test_grant_rollback_does_not_revoke_an_existing_source(
    engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    source = uuid.uuid4()
    with Session(owner_engine) as session:
        tuple_id = intern_requirements(session, f.project, _requirement(f, f.first))
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=source,
            key_ids=[f.first],
        )
        session.commit()
        replace_principal_grants(
            session, f.project, f.principal, source_kind="direct", source_id=source
        )
        session.rollback()
    assert _visible(engine, f) == {tuple_id}


def test_raw_reads_are_filtered_and_visible_records_cannot_be_declassified(
    engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    with Session(owner_engine) as session:
        first = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="Person", canonical_name="First"
        )
        hidden = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="Person", canonical_name="Second"
        )
        session.add_all([first, hidden])
        session.flush()
        first_id, hidden_id = first.id, hidden.id
        first_tuple = intern_requirements(session, f.project, _requirement(f, f.first))
        hidden_tuple = intern_requirements(session, f.project, _requirement(f, f.second))
        for entity, tuple_id in ((first_id, first_tuple), (hidden_id, hidden_tuple)):
            session.execute(
                text("UPDATE entities SET own_access_tuple_id = :tuple WHERE id = :id"),
                {"tuple": tuple_id, "id": entity},
            )
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=uuid.uuid4(),
            key_ids=[f.first],
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert set(
            session.execute(
                text("SELECT id FROM entities WHERE project_id = :p"), {"p": f.project}
            ).scalars()
        ) == {first_id}
        with pytest.raises(DBAPIError, match="governance"):
            session.execute(
                text("UPDATE entities SET own_access_tuple_id = NULL WHERE id = :id"),
                {"id": first_id},
            )
        session.rollback()
    with tenant_scope(f.tenant), principal_scope(None), Session(engine) as session:
        assert not session.execute(
            text("SELECT id FROM entities WHERE project_id = :p"), {"p": f.project}
        ).all()


def test_relationships_inherit_both_endpoints_and_follow_policy_changes(
    engine: Engine, owner_engine: Engine, access_fixture: AccessFixture
) -> None:
    f = access_fixture
    source = uuid.uuid4()
    with Session(owner_engine) as session:
        first = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="Person", canonical_name="First"
        )
        second = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="Person", canonical_name="Second"
        )
        session.add_all([first, second])
        session.flush()
        relationship = EntityRelationship(
            project_id=f.project,
            tenant_id=f.tenant,
            from_entity_id=first.id,
            to_entity_id=second.id,
            relationship_type="linked_to",
        )
        session.add(relationship)
        session.flush()
        relationship_id = relationship.id
        for entity_id, key in ((first.id, f.first), (second.id, f.second)):
            tuple_id = intern_requirements(session, f.project, _requirement(f, key))
            session.execute(
                text("UPDATE entities SET own_access_tuple_id = :tuple WHERE id = :id"),
                {"tuple": tuple_id, "id": entity_id},
            )
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=source,
            key_ids=[f.first],
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert not session.execute(
            text("SELECT id FROM entity_relationships WHERE id = :id"), {"id": relationship_id}
        ).all()
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=source,
            key_ids=[f.first, f.second],
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        assert (
            session.execute(
                text("SELECT id FROM entity_relationships WHERE id = :id"), {"id": relationship_id}
            ).scalar_one()
            == relationship_id
        )
