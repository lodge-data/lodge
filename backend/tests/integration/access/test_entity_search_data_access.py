"""Indexed candidate generation never exposes hidden record identifiers."""

import uuid

from sqlalchemy import text
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture


def test_search_candidate_ids_recheck_visibility_and_revocation(
    engine, owner_engine, access_fixture: AccessFixture
):
    f = access_fixture
    ids = []
    source = uuid.uuid4()
    with Session(owner_engine) as session:
        for key in (f.first, f.second):
            entity = Entity(
                project_id=f.project,
                tenant_id=f.tenant,
                entity_type="Person",
                canonical_name="Matching person",
                aliases=["Matching alias"],
            )
            session.add(entity)
            session.flush()
            tuple_id = intern_requirements(
                session,
                f.project,
                AccessRequirements(frozenset({ScopeRequirement(f.dimension, frozenset({key}))})),
            )
            session.execute(
                text("UPDATE entities SET own_access_tuple_id = :tuple WHERE id = :id"),
                {"tuple": tuple_id, "id": entity.id},
            )
            ids.append(entity.id)
        replace_principal_grants(
            session,
            f.project,
            f.principal,
            source_kind="direct",
            source_id=source,
            key_ids=[f.first],
        )
        session.commit()

    def candidates():
        with Session(engine) as session:
            return set(
                session.execute(
                    text("SELECT lodge_entity_search_candidate_ids(:p, :pattern)"),
                    {"p": f.project, "pattern": "%matching%"},
                ).scalars()
            )

    with tenant_scope(f.tenant), principal_scope(f.principal):
        assert candidates() == {ids[0]}
    with tenant_scope(f.tenant), principal_scope(None):
        assert not candidates()
    with tenant_scope(uuid.uuid4()), principal_scope(f.principal):
        assert not candidates()
    with Session(owner_engine) as session:
        replace_principal_grants(
            session, f.project, f.principal, source_kind="direct", source_id=source
        )
        session.commit()
    with tenant_scope(f.tenant), principal_scope(f.principal):
        assert not candidates()
    with Session(owner_engine) as session:
        session.execute(
            text("UPDATE entities SET own_access_tuple_id = NULL WHERE id = :id"),
            {"id": ids[0]},
        )
        session.commit()
    with tenant_scope(None), principal_scope(None):
        assert not candidates()
    with tenant_scope(None), principal_scope(f.principal):
        assert candidates() == {ids[0]}
