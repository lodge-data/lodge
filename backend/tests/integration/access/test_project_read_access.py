"""Postgres refuses the rows of a project the caller cannot read, whatever the query says.

Every read here is a bare statement with no project filter, issued as the
runtime role under a principal and a tenant: the application's own checks are
bypassed, so each assertion is the database policy.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.permissions.data_access.store import (
    intern_requirements,
    replace_principal_grants,
)
from backend.modules.permissions.data_access.tuples import AccessRequirements, ScopeRequirement
from backend.tests.support.project_read_world import (
    ProjectReadWorld,
    project_read_world,
    rows_seen,
)

pytestmark = pytest.mark.integration

ALL_ENTITIES = "SELECT id FROM entities"


@dataclass
class Records:
    open_a: uuid.UUID
    open_b: uuid.UUID
    open_c: uuid.UUID
    open_legacy: uuid.UUID
    restricted_a: uuid.UUID


@pytest.fixture
def world(owner_engine: Engine) -> Iterator[ProjectReadWorld]:
    with project_read_world(owner_engine) as built:
        yield built


@pytest.fixture
def records(owner_engine: Engine, world: ProjectReadWorld) -> Records:
    w = world
    made = Records(*(uuid.uuid4() for _ in range(5)))
    with owner_engine.begin() as connection:
        for entity, project, tenant in (
            (made.open_a, w.project_a, w.tenant),
            (made.open_b, w.project_b, w.tenant),
            (made.open_c, w.project_c, w.tenant),
            (made.open_legacy, w.legacy, None),
            (made.restricted_a, w.project_a, w.tenant),
        ):
            connection.execute(
                text(
                    "INSERT INTO entities (id, project_id, tenant_id, entity_type, "
                    "canonical_name, created_at, updated_at) VALUES (:id, :project, :tenant, "
                    "'person', :name, now(), now())"
                ),
                {"id": entity, "project": project, "tenant": tenant, "name": f"P {entity}"},
            )
    return made


def _as(user: uuid.UUID) -> AccessPrincipal:
    return AccessPrincipal("user", str(user))


def _entities(
    engine: Engine, w: ProjectReadWorld, principal: AccessPrincipal | None
) -> set[uuid.UUID]:
    return rows_seen(engine, principal, w.tenant, ALL_ENTITIES)


def test_a_person_without_read_sees_no_row_of_the_project(
    engine: Engine, world: ProjectReadWorld, records: Records
) -> None:
    w = world
    open_rows = {records.open_a, records.open_b, records.open_c, records.restricted_a}
    for nobody in (w.stranger, w.member_without_read, w.foreign_member):
        assert _entities(engine, w, _as(nobody)) & open_rows == set(), nobody


def test_a_reader_sees_the_open_rows_of_exactly_the_projects_they_read(
    engine: Engine, world: ProjectReadWorld, records: Records
) -> None:
    w = world
    mine = {records.open_a, records.restricted_a}
    seen = _entities(engine, w, _as(w.member))
    assert {records.open_a, records.restricted_a} <= seen
    assert not seen & {records.open_b, records.open_c}
    assert not _entities(engine, w, _as(w.group_member)) & {records.open_a, records.open_c}
    assert records.open_b in _entities(engine, w, _as(w.group_member))
    assert mine


@pytest.mark.parametrize(
    "reader", ["owner", "admin", "member", "tenant_role_holder", "tenant_group_member"]
)
def test_every_way_of_reading_project_a_opens_its_rows(
    engine: Engine, world: ProjectReadWorld, records: Records, reader: str
) -> None:
    assert records.open_a in _entities(engine, world, _as(getattr(world, reader)))


def test_group_access_opens_the_groups_project(
    engine: Engine, world: ProjectReadWorld, records: Records
) -> None:
    assert records.open_b in _entities(engine, world, _as(world.group_member))


def test_a_legacy_project_with_no_tenant_reads_like_any_other(
    engine: Engine, world: ProjectReadWorld, records: Records
) -> None:
    assert records.open_legacy in _entities(engine, world, _as(world.owner))
    assert records.open_legacy not in _entities(engine, world, _as(world.stranger))


def _define_scope(
    owner_engine: Engine, w: ProjectReadWorld, *values: str
) -> tuple[uuid.UUID, dict[str, uuid.UUID]]:
    """A scope dimension of project A with one key per value."""
    dimension = uuid.uuid4()
    keys = {value: uuid.uuid4() for value in values}
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO access_dimensions(id, tenant_id, project_id, kind, key, name) "
                "VALUES (:id, :t, :p, 'scope', 'athlete', 'athlete')"
            ),
            {"id": dimension, "t": w.tenant, "p": w.project_a},
        )
        for value, key in keys.items():
            connection.execute(
                text(
                    "INSERT INTO access_keys(id, tenant_id, project_id, dimension_id, value, "
                    "name) VALUES (:id, :t, :p, :d, :value, :value)"
                ),
                {"id": key, "t": w.tenant, "p": w.project_a, "d": dimension, "value": value},
            )
    return dimension, keys


def _grant(owner_engine: Engine, w: ProjectReadWorld, person: uuid.UUID, key: uuid.UUID) -> None:
    with Session(owner_engine) as session:
        replace_principal_grants(
            session,
            w.project_a,
            _as(person),
            source_kind="direct",
            source_id=uuid.uuid4(),
            key_ids=[key],
        )
        session.commit()


def test_a_restricted_row_still_needs_its_key(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, records: Records
) -> None:
    w = world
    dimension, keys = _define_scope(owner_engine, w, "first", "second")
    with Session(owner_engine) as session:
        tuple_id = intern_requirements(
            session,
            w.project_a,
            AccessRequirements(
                frozenset({ScopeRequirement(dimension, frozenset({keys["first"]}))})
            ),
        )
        session.execute(
            text("UPDATE entities SET own_access_tuple_id = :tuple WHERE id = :id"),
            {"tuple": tuple_id, "id": records.restricted_a},
        )
        session.commit()
    member, keyholder = _as(w.member), _as(w.tenant_role_holder)
    # Reading the project is not enough: the record asks for a key neither holds.
    assert records.open_a in _entities(engine, w, member)
    assert records.restricted_a not in _entities(engine, w, member)
    assert records.restricted_a not in _entities(engine, w, keyholder)
    _grant(owner_engine, w, w.tenant_role_holder, keys["first"])
    assert records.restricted_a in _entities(engine, w, keyholder)
    assert records.restricted_a not in _entities(engine, w, member)
    # A key without read on the project opens nothing.
    _grant(owner_engine, w, w.stranger, keys["first"])
    assert records.restricted_a not in _entities(engine, w, _as(w.stranger))
    _grant(owner_engine, w, w.member, keys["second"])
    assert records.restricted_a not in _entities(engine, w, member)


def test_losing_access_closes_the_rows_at_once(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, records: Records
) -> None:
    w = world
    assert records.open_a in _entities(engine, w, _as(w.member))
    with owner_engine.begin() as connection:
        connection.execute(text("DELETE FROM project_members WHERE user_id = :u"), {"u": w.member})
    assert records.open_a not in _entities(engine, w, _as(w.member))
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO project_members (id, tenant_id, project_id, user_id, role_id, "
                "created_at, updated_at) VALUES (gen_random_uuid(), :t, :p, :u, :r, now(), now())"
            ),
            {"t": w.tenant, "p": w.project_a, "u": w.member, "r": w.viewer_role},
        )
    assert records.open_a in _entities(engine, w, _as(w.member))


def test_policed_tables_beyond_entities_follow_the_project(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld
) -> None:
    w = world
    conversation_a, conversation_b = uuid.uuid4(), uuid.uuid4()
    with owner_engine.begin() as connection:
        for conversation, project in ((conversation_a, w.project_a), (conversation_b, w.project_b)):
            connection.execute(
                text(
                    "INSERT INTO conversations (id, project_id, user_id, tenant_id, created_at, "
                    "updated_at) VALUES (:id, :p, :u, :t, now(), now())"
                ),
                {"id": conversation, "p": project, "u": w.owner, "t": w.tenant},
            )
    sql = "SELECT id FROM conversations WHERE id = ANY(:ids)"
    ids = [conversation_a, conversation_b]
    assert rows_seen(engine, _as(w.member), w.tenant, sql, ids=ids) == {conversation_a}
    assert rows_seen(engine, _as(w.stranger), w.tenant, sql, ids=ids) == set()
    assert rows_seen(engine, _as(w.owner), w.tenant, sql, ids=ids) == set(ids)


def test_a_row_with_no_project_stays_governed_by_its_own_policies(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld
) -> None:
    w = world
    document = uuid.uuid4()
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO documents (id, tenant_id, project_id, title, source_path, "
                "created_at, updated_at) VALUES (:id, :t, NULL, 'Loose', 'loose.txt', now(), now())"
            ),
            {"id": document, "t": w.tenant},
        )
    sql = "SELECT id FROM documents WHERE id = :id"
    assert rows_seen(engine, _as(w.stranger), w.tenant, sql, id=document) == {document}


def test_writes_into_an_unreadable_project_are_refused(
    engine: Engine, world: ProjectReadWorld
) -> None:
    w = world
    insert = text(
        "INSERT INTO entities (id, project_id, tenant_id, entity_type, canonical_name, "
        "created_at, updated_at) VALUES (:id, :p, :t, 'person', 'Forged', now(), now())"
    )
    with Session(engine) as session, tenant_scope(w.tenant), principal_scope(_as(w.member)):
        session.execute(insert, {"id": uuid.uuid4(), "p": w.project_a, "t": w.tenant})
        session.rollback()
        with pytest.raises(DBAPIError, match="row-level security"):
            session.execute(insert, {"id": uuid.uuid4(), "p": w.project_b, "t": w.tenant})
        session.rollback()


def test_no_principal_still_sees_nothing(
    engine: Engine, world: ProjectReadWorld, records: Records
) -> None:
    assert _entities(engine, world, None) == set()


class TestViewersAndSessions:
    """Authority that comes from a publication or a session, not from membership."""

    def test_a_named_project_opens_for_a_person_who_is_not_a_member(
        self, engine: Engine, world: ProjectReadWorld, records: Records
    ) -> None:
        w = world
        viewer = AccessPrincipal("user", str(w.stranger), viewer_project_id=w.project_a)
        seen = _entities(engine, w, viewer)
        assert records.open_a in seen
        assert not seen & {records.open_b, records.open_c}

    def test_a_guest_of_an_app_reads_only_the_apps_project(
        self, engine: Engine, world: ProjectReadWorld, records: Records
    ) -> None:
        w = world
        guest = AccessPrincipal("guest", str(uuid.uuid4()), viewer_project_id=w.project_b)
        seen = _entities(engine, w, guest)
        assert records.open_b in seen
        assert not seen & {records.open_a, records.open_c}

    def test_an_anonymous_reader_of_an_app_reads_only_the_apps_project(
        self, engine: Engine, world: ProjectReadWorld, records: Records
    ) -> None:
        w = world
        reader = AccessPrincipal(
            "public_app", f"public-app:{uuid.uuid4()}", viewer_project_id=w.project_c
        )
        seen = _entities(engine, w, reader)
        assert records.open_c in seen
        assert not seen & {records.open_a, records.open_b}

    def test_a_named_project_adds_to_what_a_member_already_reads(
        self, engine: Engine, world: ProjectReadWorld, records: Records
    ) -> None:
        w = world
        member_in_an_app = AccessPrincipal("user", str(w.member), viewer_project_id=w.project_b)
        assert {records.open_a, records.open_b} <= _entities(engine, w, member_in_an_app)

    def test_a_guest_or_app_principal_with_no_named_project_reads_nothing(
        self, engine: Engine, world: ProjectReadWorld, records: Records
    ) -> None:
        w = world
        everything = {
            records.open_a,
            records.open_b,
            records.open_c,
            records.open_legacy,
            records.restricted_a,
        }
        for kind in ("guest", "public_app"):
            seen = _entities(engine, w, AccessPrincipal(kind, "persisted-viewer"))
            assert not seen & everything, kind

    def test_a_person_with_no_named_project_and_no_membership_reads_nothing(
        self, engine: Engine, world: ProjectReadWorld, records: Records
    ) -> None:
        assert _entities(engine, world, _as(world.stranger)) == set()

    def test_the_named_project_never_reaches_another_tenant(
        self, engine: Engine, world: ProjectReadWorld, records: Records
    ) -> None:
        w = world
        viewer = AccessPrincipal("user", str(w.stranger), viewer_project_id=w.foreign)
        assert (
            rows_seen(engine, viewer, w.tenant, ALL_ENTITIES)
            & {
                records.open_a,
                records.open_b,
            }
            == set()
        )


class TestTheReadableTableIsOnlyWrittenByItsTriggers:
    def test_the_runtime_role_cannot_grant_itself_a_project(
        self, engine: Engine, world: ProjectReadWorld
    ) -> None:
        w = world
        with Session(engine) as session, tenant_scope(w.tenant), principal_scope(_as(w.stranger)):
            with pytest.raises(DBAPIError, match="row-level security|permission denied"):
                session.execute(
                    text(
                        "INSERT INTO principal_readable_projects (tenant_id, principal_kind, "
                        "principal_id, project_id) VALUES (:t, 'user', :u, :p)"
                    ),
                    {"t": w.tenant, "u": str(w.stranger), "p": w.project_a},
                )
            session.rollback()

    def test_a_person_sees_only_their_own_rows(
        self, engine: Engine, world: ProjectReadWorld
    ) -> None:
        w = world
        sql = "SELECT project_id FROM principal_readable_projects"
        assert rows_seen(engine, _as(w.member), w.tenant, sql) == {w.project_a}
        assert rows_seen(engine, _as(w.stranger), w.tenant, sql) == set()
        assert rows_seen(engine, None, w.tenant, sql) == set()

    def test_another_tenants_rows_are_hidden(self, engine: Engine, world: ProjectReadWorld) -> None:
        w = world
        sql = "SELECT project_id FROM principal_readable_projects"
        assert w.foreign not in rows_seen(engine, _as(w.owner), w.tenant, sql)
        # Seen from the other tenant, only the legacy project with no tenant remains.
        assert rows_seen(engine, _as(w.owner), w.other_tenant, sql) == {w.legacy}


def test_tables_without_a_project_column_follow_their_parents_project(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, records: Records
) -> None:
    w = world
    document_a, document_b = uuid.uuid4(), uuid.uuid4()
    chunk_a, chunk_b, cache_a, cache_b = (uuid.uuid4() for _ in range(4))
    workspace_a, link_a = uuid.uuid4(), uuid.uuid4()
    with owner_engine.begin() as connection:
        for document, project in ((document_a, w.project_a), (document_b, w.project_b)):
            connection.execute(
                text(
                    "INSERT INTO documents (id, tenant_id, project_id, title, source_path, "
                    "created_at, updated_at) VALUES (:id, :t, :p, 'D', 'd.txt', now(), now())"
                ),
                {"id": document, "t": w.tenant, "p": project},
            )
        for chunk, document in ((chunk_a, document_a), (chunk_b, document_b)):
            connection.execute(
                text(
                    "INSERT INTO document_chunks (id, tenant_id, document_id, chunk_index, "
                    "content, created_at, updated_at) VALUES (:id, :t, :d, 0, 'c', now(), now())"
                ),
                {"id": chunk, "t": w.tenant, "d": document},
            )
        # The cache rows' source references are not what is under test.
        connection.execute(text("SET LOCAL session_replication_role = replica"))
        for cache, entity in ((cache_a, records.open_a), (cache_b, records.open_b)):
            connection.execute(
                text(
                    "INSERT INTO entity_timeseries_cache (id, tenant_id, entity_id, ref_id, "
                    "property_name, value_type, observed_at, created_at, updated_at) "
                    "VALUES (:id, :t, :e, gen_random_uuid(), 'score', 'number', ARRAY[now()], "
                    "now(), now())"
                ),
                {"id": cache, "t": w.tenant, "e": entity},
            )
        connection.execute(
            text(
                "INSERT INTO network_workspaces (id, tenant_id, project_id, name, source_type, "
                "created_at, updated_at) VALUES (:id, :t, :p, 'N', 'entities', now(), now())"
            ),
            {"id": workspace_a, "t": w.tenant, "p": w.project_a},
        )
        connection.execute(
            text(
                "INSERT INTO network_workspace_entities (id, tenant_id, workspace_id, entity_id, "
                "created_at, updated_at) VALUES (:id, :t, :w, :e, now(), now())"
            ),
            {"id": link_a, "t": w.tenant, "w": workspace_a, "e": records.open_a},
        )
        connection.execute(text("SET LOCAL session_replication_role = origin"))
    chunks = "SELECT id FROM document_chunks WHERE id = ANY(:ids)"
    cache = "SELECT id FROM entity_timeseries_cache WHERE id = ANY(:ids)"
    links = "SELECT id FROM network_workspace_entities WHERE id = ANY(:ids)"
    member, stranger = _as(w.member), _as(w.stranger)
    assert rows_seen(engine, member, w.tenant, chunks, ids=[chunk_a, chunk_b]) == {chunk_a}
    assert rows_seen(engine, stranger, w.tenant, chunks, ids=[chunk_a, chunk_b]) == set()
    assert rows_seen(engine, member, w.tenant, cache, ids=[cache_a, cache_b]) == {cache_a}
    assert rows_seen(engine, stranger, w.tenant, cache, ids=[cache_a, cache_b]) == set()
    assert rows_seen(engine, member, w.tenant, links, ids=[link_a]) == {link_a}
    assert rows_seen(engine, stranger, w.tenant, links, ids=[link_a]) == set()
    viewer = AccessPrincipal("user", str(w.stranger), viewer_project_id=w.project_b)
    assert rows_seen(engine, viewer, w.tenant, chunks, ids=[chunk_a, chunk_b]) == {chunk_b}


def test_a_tombstone_is_readable_only_with_its_project(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld
) -> None:
    w = world
    in_a, in_b = uuid.uuid4(), uuid.uuid4()
    with owner_engine.begin() as connection:
        for entity, project in ((in_a, w.project_a), (in_b, w.project_b)):
            connection.execute(
                text(
                    "INSERT INTO entity_tombstones (tenant_id, entity_id, project_id, reason) "
                    "VALUES (:t, :e, :p, 'deleted')"
                ),
                {"t": w.tenant, "e": entity, "p": project},
            )
    sql = "SELECT entity_id FROM entity_tombstones WHERE entity_id = ANY(:ids)"
    ids = [in_a, in_b]
    assert rows_seen(engine, _as(w.member), w.tenant, sql, ids=ids) == {in_a}
    assert rows_seen(engine, _as(w.stranger), w.tenant, sql, ids=ids) == set()
    assert rows_seen(engine, _as(w.owner), w.tenant, sql, ids=ids) == {in_a, in_b}
