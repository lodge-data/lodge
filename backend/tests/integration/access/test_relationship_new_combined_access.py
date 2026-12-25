"""A new relationship whose endpoint labels combine into a new label is writable.

The record-access guard combines the endpoints' labels in a BEFORE trigger. When
that combination is new, the trigger creates it and its visibility rows, but the
row-security check reads visibility with the statement's starting snapshot and
cannot see them, so a reader allowed to see both endpoints was refused.
Migration 0945 lets the write check fall back to a fresh read of the caller's
own visibility rows, so every writer (ORM, bulk, set-based, raw SQL) works.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.modules.ontology.tabular_mapping.materialization.relationship_buffers import (
    _RELATIONSHIP_INSERT_COLUMNS,
    persist_relationship_insert_values,
)
from backend.modules.ontology.tabular_mapping.materialization.relationships import (
    persist_new_tabular_relationships,
)
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.data_access import AccessFixture
from backend.tests.support.data_access import access_fixture as access_fixture

pytestmark = pytest.mark.integration

_FRESH = "lodge_access_tuple_visible_now(access_tuple_id)"


def _scope(dimension: uuid.UUID, *keys: uuid.UUID) -> AccessRequirements:
    return AccessRequirements(scopes=frozenset({ScopeRequirement(dimension, frozenset(keys))}))


def _labelled_endpoints(owner_engine, f: AccessFixture, *, grant: bool) -> tuple[uuid.UUID, ...]:
    """Two entities carrying different labels; their combination does not exist yet."""
    with Session(owner_engine) as owner:
        if grant:
            replace_principal_grants(
                owner,
                f.project,
                f.principal,
                source_kind="direct",
                source_id=uuid.uuid4(),
                dimension_ids=[f.dimension],
            )
        first = intern_requirements(owner, f.project, _scope(f.dimension, f.first, f.second))
        second = intern_requirements(owner, f.project, _scope(f.dimension, f.second))
        athlete, person = (
            Entity(project_id=f.project, tenant_id=f.tenant, entity_type=kind, canonical_name=kind)
            for kind in ("athlete_record", "person")
        )
        owner.add_all([athlete, person])
        owner.flush()
        for entity, label in ((athlete, first), (person, second)):
            owner.execute(
                text("UPDATE entities SET own_access_tuple_id=:label WHERE id=:entity"),
                {"label": label, "entity": entity.id},
            )
        owner.commit()
        return athlete.id, person.id


def _label_count(owner_engine, f: AccessFixture) -> int:
    with owner_engine.connect() as connection:
        return connection.scalar(
            text("SELECT count(*) FROM access_tuples WHERE project_id=:p"), {"p": f.project}
        )


def _link_label_is_set(owner_engine, link_id: uuid.UUID) -> bool:
    with owner_engine.connect() as connection:
        return connection.scalar(
            text("SELECT access_tuple_id IS NOT NULL FROM entity_relationships WHERE id=:id"),
            {"id": link_id},
        )


@contextmanager
def _writer(engine, f: AccessFixture) -> Iterator[Session]:
    """The run's own principal, as the pipeline worker writes."""
    with tenant_scope(f.tenant), principal_scope(f.principal), Session(engine) as session:
        yield session


def _link(f: AccessFixture, athlete: uuid.UUID, person: uuid.UUID) -> EntityRelationship:
    return EntityRelationship(
        id=uuid.uuid4(),
        project_id=f.project,
        tenant_id=f.tenant,
        from_entity_id=athlete,
        to_entity_id=person,
        relationship_type="athlete_record_for",
    )


def test_orm_insert_carries_a_new_combined_label(engine, owner_engine, access_fixture):
    f = access_fixture
    athlete, person = _labelled_endpoints(owner_engine, f, grant=True)
    labels_before = _label_count(owner_engine, f)
    with _writer(engine, f) as session:
        session.add(_link(f, athlete, person))
        session.commit()
    assert _label_count(owner_engine, f) == labels_before + 1
    with owner_engine.connect() as connection:
        requirements = connection.scalar(
            text(
                "SELECT t.scope_requirements FROM entity_relationships r "
                "JOIN access_tuples t ON t.id = r.access_tuple_id WHERE r.from_entity_id=:a"
            ),
            {"a": athlete},
        )
    # Both endpoints' requirements still govern the link.
    assert sorted(len(item["acceptable_keys"]) for item in requirements) == [1, 2]


def test_materialization_bulk_insert_carries_a_new_combined_label(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    athlete, person = _labelled_endpoints(owner_engine, f, grant=True)
    link = _link(f, athlete, person)
    with _writer(engine, f) as session:
        persist_new_tabular_relationships(session, relationships=[link])
        session.commit()
    assert _link_label_is_set(owner_engine, link.id)


def test_materialization_set_based_insert_carries_a_new_combined_label(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    athlete, person = _labelled_endpoints(owner_engine, f, grant=True)
    row = dict.fromkeys(_RELATIONSHIP_INSERT_COLUMNS) | {
        "id": uuid.uuid4(),
        "created_at": utcnow(),
        "updated_at": utcnow(),
        "tenant_id": f.tenant,
        "project_id": f.project,
        "from_entity_id": athlete,
        "to_entity_id": person,
        "relationship_type": "athlete_record_for",
        "properties": {},
        "review_status": "accepted",
    }
    with _writer(engine, f) as session:
        persist_relationship_insert_values(session, relationships=[row])
        session.commit()
    assert _link_label_is_set(owner_engine, row["id"])


def test_reader_without_the_grant_is_still_refused(engine, owner_engine, access_fixture):
    f = access_fixture
    athlete, person = _labelled_endpoints(owner_engine, f, grant=False)
    with _writer(engine, f) as session:
        session.add(_link(f, athlete, person))
        # Without visibility of the endpoints the write is refused, as before.
        with pytest.raises(DBAPIError):
            session.commit()


def test_one_statement_creating_two_new_combinations_is_allowed(
    engine, owner_engine, access_fixture
):
    f = access_fixture
    athlete, person = _labelled_endpoints(owner_engine, f, grant=True)
    with Session(owner_engine) as owner:
        other_label = intern_requirements(owner, f.project, _scope(f.dimension, f.first))
        other = Entity(
            project_id=f.project, tenant_id=f.tenant, entity_type="person", canonical_name="Other"
        )
        owner.add(other)
        owner.flush()
        owner.execute(
            text("UPDATE entities SET own_access_tuple_id=:label WHERE id=:entity"),
            {"label": other_label, "entity": other.id},
        )
        owner.commit()
        other_id = other.id
    labels_before = _label_count(owner_engine, f)
    with _writer(engine, f) as session:
        session.execute(
            text(
                "INSERT INTO entity_relationships(id,tenant_id,project_id,from_entity_id,"
                "to_entity_id,relationship_type,properties,created_at,updated_at) "
                "SELECT gen_random_uuid(),:t,:p,:a,target,'athlete_record_for','{}',now(),now() "
                "FROM unnest(CAST(:targets AS uuid[])) target"
            ),
            {"t": f.tenant, "p": f.project, "a": athlete, "targets": [person, other_id]},
        )
        session.commit()
    assert _label_count(owner_engine, f) == labels_before + 2


def test_every_record_access_write_check_has_the_fresh_fallback_and_reads_do_not(owner_engine):
    with owner_engine.connect() as connection:
        policies = connection.execute(
            text(
                "SELECT c.relname, pg_get_expr(p.polqual, p.polrelid), "
                "pg_get_expr(p.polwithcheck, p.polrelid) "
                "FROM pg_policy p JOIN pg_class c ON c.oid = p.polrelid "
                "WHERE p.polname = 'lodge_record_access'"
            )
        ).all()
        volatile, invoker = connection.execute(
            text(
                "SELECT provolatile = 'v', NOT prosecdef FROM pg_proc "
                "WHERE oid = 'public.lodge_access_tuple_visible_now(uuid)'::regprocedure"
            )
        ).one()
    tables = {table for table, _, _ in policies}
    assert {"entity_relationships", "ontology_property_values"} <= tables
    assert all(_FRESH in check for _, _, check in policies)
    assert not any(_FRESH in read for _, read, _ in policies)
    # A STABLE function would reuse the statement snapshot; a definer would skip
    # the caller's row security.
    assert volatile and invoker
