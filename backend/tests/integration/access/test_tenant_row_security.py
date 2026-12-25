"""Postgres enforces tenant isolation on the runtime role, whatever the query says.

Rows are written as the schema owner (row security does not apply to it) and
read back as the runtime role with no tenant filter at all, so every assertion
is the database's policy, not an application filter.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass

import pytest
from psycopg2.errors import InsufficientPrivilege
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.io.postgres_copy import copy_insert_text_rows
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.modules.ontology.entity_names import find_active_entity_id_by_name

pytestmark = pytest.mark.integration


@dataclass(frozen=True)
class World:
    tenant_a: uuid.UUID
    tenant_b: uuid.UUID
    project_a: uuid.UUID
    project_b: uuid.UUID
    project_shared: uuid.UUID
    user: uuid.UUID
    conversation_a: uuid.UUID
    conversation_b: uuid.UUID
    conversation_untenanted_in_a: uuid.UUID
    conversation_untenanted_in_b: uuid.UUID
    conversation_in_legacy_project: uuid.UUID
    message_a: uuid.UUID
    message_untenanted: uuid.UUID
    model_shared: uuid.UUID
    model_a: uuid.UUID
    model_b: uuid.UUID


@pytest.fixture
def world(owner_engine: Engine) -> Iterator[World]:
    ids = {name: uuid.uuid4() for name in World.__dataclass_fields__}
    w = World(**ids)
    with owner_engine.begin() as conn:
        for tenant in (w.tenant_a, w.tenant_b):
            conn.execute(
                text(
                    "INSERT INTO tenants (id, name, slug, display_name, status, settings_json, "
                    "created_at, updated_at) VALUES (:id, :name, :slug, :name, 'active', "
                    "'{}'::jsonb, now(), now())"
                ),
                {"id": tenant, "name": f"t-{tenant}", "slug": f"t-{tenant.hex[:12]}"},
            )
        conn.execute(
            text(
                "INSERT INTO users (id, email, display_name, force_password_change, created_at, "
                "updated_at) VALUES (:id, :email, 'RLS', false, now(), now())"
            ),
            {"id": w.user, "email": f"rls-{w.user}@test.local"},
        )
        for tenant in (w.tenant_a, w.tenant_b):
            conn.execute(
                text("INSERT INTO tenant_memberships (user_id, tenant_id) VALUES (:user, :tenant)"),
                {"user": w.user, "tenant": tenant},
            )
        for project, tenant in (
            (w.project_a, w.tenant_a),
            (w.project_b, w.tenant_b),
            (w.project_shared, None),
        ):
            conn.execute(
                text(
                    "INSERT INTO projects (id, name, owner_id, tenant_id, created_at, updated_at) "
                    "VALUES (:id, 'RLS', :owner, :tenant, now(), now())"
                ),
                {"id": project, "owner": w.user, "tenant": tenant},
            )
        for conversation, project, tenant in (
            (w.conversation_a, w.project_a, w.tenant_a),
            (w.conversation_b, w.project_b, w.tenant_b),
            (w.conversation_untenanted_in_a, w.project_a, None),
            (w.conversation_untenanted_in_b, w.project_b, None),
            (w.conversation_in_legacy_project, w.project_shared, None),
        ):
            conn.execute(
                text(
                    "INSERT INTO conversations (id, project_id, user_id, tenant_id, created_at, "
                    "updated_at) VALUES (:id, :project, :user, :tenant, now(), now())"
                ),
                {"id": conversation, "project": project, "user": w.user, "tenant": tenant},
            )
        for message, tenant in ((w.message_a, w.tenant_a), (w.message_untenanted, None)):
            conn.execute(
                text(
                    "INSERT INTO messages (id, conversation_id, role, content, tenant_id, "
                    "created_at, updated_at) VALUES (:id, :conversation, 'user', 'hi', :tenant, "
                    "now(), now())"
                ),
                {"id": message, "conversation": w.conversation_a, "tenant": tenant},
            )
        for model, tenant in (
            (w.model_shared, None),
            (w.model_a, w.tenant_a),
            (w.model_b, w.tenant_b),
        ):
            conn.execute(
                text(
                    "INSERT INTO llm_models (id, provider, model_id, display_name, "
                    "supports_vision, supports_reasoning, tenant_id) VALUES (:id, 'test', :model, "
                    "'RLS', false, false, :tenant)"
                ),
                {"id": model, "model": f"rls-{model}", "tenant": tenant},
            )
    yield w
    with owner_engine.begin() as conn:
        conn.execute(
            text("DELETE FROM llm_models WHERE id = ANY(:ids)"),
            {"ids": [w.model_shared, w.model_a, w.model_b]},
        )
        conn.execute(
            text("DELETE FROM messages WHERE conversation_id = ANY(:ids)"),
            {
                "ids": [
                    w.conversation_a,
                    w.conversation_b,
                    w.conversation_untenanted_in_a,
                    w.conversation_untenanted_in_b,
                    w.conversation_in_legacy_project,
                ]
            },
        )
        conn.execute(
            text("DELETE FROM conversations WHERE project_id = ANY(:ids)"),
            {"ids": [w.project_a, w.project_b, w.project_shared]},
        )
        conn.execute(
            text("DELETE FROM projects WHERE id = ANY(:ids)"),
            {"ids": [w.project_a, w.project_b, w.project_shared]},
        )
        conn.execute(text("DELETE FROM users WHERE id = :id"), {"id": w.user})
        conn.execute(
            text("DELETE FROM tenants WHERE id = ANY(:ids)"), {"ids": [w.tenant_a, w.tenant_b]}
        )


@contextmanager
def _reader(w: World, tenant: uuid.UUID | None) -> Iterator[None]:
    """The owner of every project here, a member of both organizations.

    Project access therefore never hides a row: what does is the tenant.
    """
    with tenant_scope(tenant), principal_scope(AccessPrincipal("user", str(w.user))):
        yield


def _ids(session: Session, sql: str, **params) -> set[uuid.UUID]:
    return {row[0] for row in session.execute(text(sql), params).all()}


def _conversations(session: Session, w: World) -> set[uuid.UUID]:
    return _ids(
        session,
        "SELECT id FROM conversations WHERE project_id = ANY(:projects)",
        projects=[w.project_a, w.project_b, w.project_shared],
    )


def test_a_tenant_sees_its_rows_and_untenanted_rows_of_projects_it_may_open(
    engine: Engine, world: World
) -> None:
    # A legacy project with no tenant is open to every tenant (project access
    # never reports a tenant mismatch for it), so its untenanted rows are too.
    w = world
    with Session(engine) as session, _reader(w, w.tenant_a):
        assert _conversations(session, w) == {
            w.conversation_a,
            w.conversation_untenanted_in_a,
            w.conversation_in_legacy_project,
        }
    with Session(engine) as session, _reader(w, w.tenant_b):
        assert _conversations(session, w) == {
            w.conversation_b,
            w.conversation_untenanted_in_b,
            w.conversation_in_legacy_project,
        }


def test_strict_tables_need_the_callers_tenant(engine: Engine, world: World) -> None:
    w = world
    with Session(engine) as session, _reader(w, w.tenant_a):
        assert _ids(
            session, "SELECT id FROM messages WHERE conversation_id = :c", c=w.conversation_a
        ) == {w.message_a}


def test_catalog_rows_without_a_tenant_are_shared(engine: Engine, world: World) -> None:
    w = world
    models = [w.model_shared, w.model_a, w.model_b]
    with Session(engine) as session, _reader(w, w.tenant_a):
        assert _ids(session, "SELECT id FROM llm_models WHERE id = ANY(:ids)", ids=models) == {
            w.model_shared,
            w.model_a,
        }
        projects = [w.project_a, w.project_b, w.project_shared]
        assert _ids(session, "SELECT id FROM projects WHERE id = ANY(:ids)", ids=projects) == {
            w.project_a,
            w.project_shared,
        }


def test_a_transaction_without_a_tenant_sees_every_row(engine: Engine, world: World) -> None:
    w = world
    with Session(engine) as session, _reader(w, None):
        assert len(_conversations(session, w)) == 5


def test_writes_cannot_reach_or_create_another_tenants_rows(engine: Engine, world: World) -> None:
    w = world
    with Session(engine) as session, _reader(w, w.tenant_a):
        updated = session.execute(
            text("UPDATE conversations SET updated_at = now() WHERE id = :id"),
            {"id": w.conversation_b},
        )
        assert updated.rowcount == 0
        with pytest.raises(DBAPIError, match="row-level security"):
            session.execute(
                text(
                    "INSERT INTO conversations (id, project_id, user_id, tenant_id, created_at, "
                    "updated_at) VALUES (:id, :project, :user, :tenant, now(), now())"
                ),
                {"id": uuid.uuid4(), "project": w.project_b, "user": w.user, "tenant": w.tenant_b},
            )
        session.rollback()
    with Session(engine) as session, _reader(w, w.tenant_a):
        with pytest.raises(DBAPIError, match="row-level security"):
            session.execute(
                text(
                    "INSERT INTO llm_models (id, provider, model_id, display_name, "
                    "supports_vision, supports_reasoning, tenant_id) VALUES (:id, 'test', :m, "
                    "'RLS', false, false, NULL)"
                ),
                {"id": uuid.uuid4(), "m": f"rls-{uuid.uuid4()}"},
            )
        session.rollback()


def test_an_insert_that_omits_the_tenant_takes_the_callers(engine: Engine, world: World) -> None:
    w = world
    conversation = uuid.uuid4()
    with Session(engine) as session, _reader(w, w.tenant_a):
        session.execute(
            text(
                "INSERT INTO conversations (id, project_id, user_id, created_at, updated_at) "
                "VALUES (:id, :project, :user, now(), now())"
            ),
            {"id": conversation, "project": w.project_a, "user": w.user},
        )
        tenant = session.execute(
            text("SELECT tenant_id FROM conversations WHERE id = :id"), {"id": conversation}
        ).scalar_one()
        session.rollback()
    assert tenant == w.tenant_a


def test_tenant_flows_may_write_shared_deployment_rows(engine: Engine, world: World) -> None:
    w = world
    key = f"rls-{uuid.uuid4()}"
    with Session(engine) as session, _reader(w, w.tenant_a):
        session.execute(
            text(
                "INSERT INTO dynamic_partition_keys (id, spec_name, partition_key, created_at) "
                "VALUES (:id, 'rls-spec', :key, now())"
            ),
            {"id": uuid.uuid4(), "key": key},
        )
        assert (
            session.execute(
                text("SELECT tenant_id FROM dynamic_partition_keys WHERE partition_key = :key"),
                {"key": key},
            ).scalar_one()
            is None
        )
        session.rollback()


def _insert_entity(owner_engine: Engine, entity_id: uuid.UUID, project, tenant, name: str) -> None:
    with owner_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO entities (id, project_id, tenant_id, entity_type, canonical_name, "
                "created_at, updated_at) "
                "VALUES (:id, :project, :tenant, 'person', :name, now(), now())"
            ),
            {"id": entity_id, "project": project, "tenant": tenant, "name": name},
        )


def test_record_tables_refuse_other_tenants_reads_and_writes(
    engine: Engine, owner_engine: Engine, world: World
) -> None:
    w = world
    entity_b = uuid.uuid4()
    _insert_entity(owner_engine, entity_b, w.project_b, w.tenant_b, "Tenant B person")
    try:
        with Session(engine) as session, _reader(w, w.tenant_a):
            assert _ids(session, "SELECT id FROM entities WHERE id = :id", id=entity_b) == set()
            updated = session.execute(
                text("UPDATE entities SET canonical_name = 'taken' WHERE id = :id"),
                {"id": entity_b},
            )
            assert updated.rowcount == 0
            with pytest.raises(DBAPIError, match="row-level security"):
                session.execute(
                    text(
                        "INSERT INTO entities (id, project_id, tenant_id, entity_type, "
                        "canonical_name, created_at, updated_at) VALUES (:id, :project, :tenant, "
                        "'person', 'forged', now(), now())"
                    ),
                    {"id": uuid.uuid4(), "project": w.project_b, "tenant": w.tenant_b},
                )
            session.rollback()
    finally:
        with owner_engine.begin() as conn:
            conn.execute(text("DELETE FROM entities WHERE id = :id"), {"id": entity_b})


def test_a_name_lookup_uses_its_index_under_row_security(
    engine: Engine, owner_engine: Engine, world: World
) -> None:
    # Postgres does not evaluate the index's name expression ahead of a row
    # policy, so a plain lookup by the runtime role reads every record of the
    # type. The lookup must reach the index and still return only visible rows.
    w = world
    found, other = uuid.uuid4(), uuid.uuid4()
    _insert_entity(owner_engine, found, w.project_a, w.tenant_a, "  Jane   Doe ")
    _insert_entity(owner_engine, other, w.project_b, w.tenant_b, "Jane Doe")
    # Enough other people that the name index is the cheapest way in.
    with owner_engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO entities (id, project_id, tenant_id, entity_type, canonical_name, "
                "created_at, updated_at) SELECT gen_random_uuid(), :project, :tenant, 'person', "
                "'Filler person ' || n, now(), now() FROM generate_series(1, 2000) n"
            ),
            {"project": w.project_a, "tenant": w.tenant_a},
        )
        conn.execute(text("ANALYZE entities"))
    scans = text(
        "SELECT pg_stat_get_xact_numscans('ix_entities_active_type_normalized_name'::regclass::oid)"
    )
    try:
        with Session(engine) as session, _reader(w, w.tenant_a):

            def lookup(project: uuid.UUID, tenant: uuid.UUID) -> uuid.UUID | None:
                return find_active_entity_id_by_name(
                    session,
                    project_id=project,
                    tenant_id=tenant,
                    entity_type="person",
                    name="jane doe",
                )

            before = session.scalar(scans)
            assert lookup(w.project_a, w.tenant_a) == found
            assert session.scalar(scans) > before
            assert lookup(w.project_b, w.tenant_b) is None
            session.rollback()
    finally:
        with owner_engine.begin() as conn:
            conn.execute(
                text(
                    "DELETE FROM entities WHERE id = ANY(:ids) OR (project_id = :project "
                    "AND canonical_name LIKE 'Filler person %')"
                ),
                {"ids": [found, other], "project": w.project_a},
            )
            conn.execute(text("ANALYZE entities"))


def test_bulk_copy_into_a_policed_table_is_checked_like_an_insert(
    engine: Engine, world: World
) -> None:
    # Postgres refuses COPY FROM into a table whose row security applies to
    # the caller, so the bulk writer stages the rows and inserts them; the
    # policy then checks them exactly as it checks an INSERT.
    w = world
    columns = ["id", "project_id", "user_id", "tenant_id", "created_at", "updated_at"]
    allowed = uuid.uuid4()
    with Session(engine) as session, _reader(w, w.tenant_a):
        written = copy_insert_text_rows(
            session,
            table_name="conversations",
            column_names=columns,
            rows=[[allowed, w.project_a, w.user, w.tenant_a, "now", "now"]],
        )
        session.commit()
    assert written == 1
    with Session(engine) as session, _reader(w, w.tenant_a):
        assert allowed in _conversations(session, w)
        with pytest.raises(InsufficientPrivilege, match="row-level security"):
            copy_insert_text_rows(
                session,
                table_name="conversations",
                column_names=columns,
                rows=[[uuid.uuid4(), w.project_b, w.user, w.tenant_b, "now", "now"]],
            )
        session.rollback()
