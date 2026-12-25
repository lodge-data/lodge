"""Tenant reports read every project's counts without reading its records.

A holder of ``tenant.asset.manage`` who is a member of no project still gets
per-project counts, bytes and statuses, because the database functions check the
capability themselves and return only aggregates. Anyone else, including a project
member, is refused by the function, so project SQL run as the runtime role cannot
use it to read counts.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from psycopg2.errors import InsufficientPrivilege
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.tests.support.project_read_world import (
    ProjectReadWorld,
    add_group,
    add_role,
    add_tenant_grant,
    project_read_world,
    readable_projects,
)

pytestmark = pytest.mark.integration

STORAGE = "SELECT * FROM public.lodge_admin_storage_footprint()"
SUMMARY = "SELECT * FROM public.lodge_admin_asset_health_summary()"
EXCEPTIONS = "SELECT * FROM public.lodge_admin_asset_health_exceptions(100)"


@pytest.fixture
def world(owner_engine: Engine) -> Iterator[ProjectReadWorld]:
    with project_read_world(owner_engine) as built:
        yield built


@pytest.fixture
def manager(owner_engine: Engine, world: ProjectReadWorld) -> dict[str, uuid.UUID]:
    """A role holding only tenant.asset.manage, granted directly and through a group."""
    w = world
    role = uuid.uuid4()
    group = uuid.uuid4()
    with owner_engine.begin() as connection:
        add_role(
            connection,
            role,
            w.tenant,
            scope="tenant",
            capabilities=["tenant.asset.manage", "tenant.settings.read"],
            reads=False,
        )
        add_tenant_grant(connection, w.tenant, role, user=w.stranger)
        add_group(connection, group, w.tenant, [w.member_without_read])
        add_tenant_grant(connection, w.tenant, role, group=group)
    yield {"role": role, "group": group}
    with owner_engine.begin() as connection:
        connection.execute(text("DELETE FROM tenant_role_grants WHERE role_id = :r"), {"r": role})
        connection.execute(text("DELETE FROM groups WHERE id = :g"), {"g": group})
        connection.execute(text("DELETE FROM role_definitions WHERE id = :r"), {"r": role})


@pytest.fixture
def assets(owner_engine: Engine, world: ProjectReadWorld) -> dict[str, uuid.UUID]:
    """A document with chunks in project A and in the other tenant's project."""
    w = world
    ids = {"doc_a": uuid.uuid4(), "doc_foreign": uuid.uuid4(), "restricted": uuid.uuid4()}
    with owner_engine.begin() as connection:
        for key, project, tenant, chunks in (
            ("doc_a", w.project_a, w.tenant, 3),
            ("doc_foreign", w.foreign, w.other_tenant, 90),
            ("restricted", w.project_a, w.tenant, 7),
        ):
            connection.execute(
                text(
                    "INSERT INTO documents (id, tenant_id, project_id, title, source_path, "
                    "chunk_count, created_at, updated_at) VALUES (:id, :t, :p, :title, 'x.txt', "
                    ":chunks, now(), now())"
                ),
                {
                    "id": ids[key],
                    "t": tenant,
                    "p": project,
                    "title": f"Doc {key}",
                    "chunks": chunks,
                },
            )
    return ids


def _call(
    engine: Engine, person: uuid.UUID, tenant: uuid.UUID | None, sql: str, kind: str = "user"
) -> list:
    with (
        Session(engine) as session,
        tenant_scope(tenant),
        principal_scope(
            AccessPrincipal(kind, str(person))  # type: ignore[arg-type]
        ),
    ):
        try:
            return list(session.execute(text(sql)).all())
        finally:
            session.rollback()


def test_a_holder_who_is_a_member_of_no_project_gets_the_counts(
    engine: Engine, world: ProjectReadWorld, manager: dict, assets: dict
) -> None:
    w = world
    for person in (w.stranger, w.member_without_read):
        rows = _call(engine, person, w.tenant, STORAGE)
        by_project = {row.project_id: row for row in rows}
        assert set(by_project) == {w.project_a}, person
        assert (
            by_project[w.project_a].document_count,
            by_project[w.project_a].document_chunks,
        ) == (
            2,
            10,
        )
        assert by_project[w.project_a].project_name == "Readable"


def test_the_same_holder_reads_no_record_directly(
    engine: Engine, world: ProjectReadWorld, manager: dict, assets: dict
) -> None:
    w = world
    with (
        Session(engine) as session,
        tenant_scope(w.tenant),
        principal_scope(AccessPrincipal("user", str(w.stranger))),
    ):
        assert session.execute(text("SELECT id FROM documents")).all() == []


@pytest.mark.parametrize("sql", [STORAGE, SUMMARY, EXCEPTIONS])
def test_anyone_without_the_capability_is_refused_by_the_function(
    engine: Engine, world: ProjectReadWorld, manager: dict, assets: dict, sql: str
) -> None:
    w = world
    # A project member, an owner, a holder of a role with another capability, a person
    # of no grant, a service account and a caller with no principal.
    for person in (w.member, w.group_member, w.tenant_role_holder, w.foreign_member):
        with pytest.raises(DBAPIError) as refused:
            _call(engine, person, w.tenant, sql)
        assert isinstance(refused.value.orig, InsufficientPrivilege), person
    with pytest.raises(DBAPIError):
        _call(engine, w.stranger, w.tenant, sql, kind="service_account")
    with Session(engine) as session, tenant_scope(w.tenant), principal_scope(None):
        with pytest.raises(DBAPIError):
            session.execute(text(sql))
        session.rollback()
    # No tenant in scope: a grant holder names the tenant by their request.
    with pytest.raises(DBAPIError):
        _call(engine, w.stranger, None, sql)


def test_a_holder_in_one_tenant_sees_nothing_of_another(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, manager: dict, assets: dict
) -> None:
    w = world
    rows = _call(engine, w.stranger, w.tenant, STORAGE)
    assert w.foreign not in {row.project_id for row in rows}
    # Seen from the other tenant the same grant holds nothing.
    with pytest.raises(DBAPIError):
        _call(engine, w.stranger, w.other_tenant, STORAGE)


def test_administrators_and_tenant_administrator_roles_report_on_their_tenant(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, assets: dict
) -> None:
    w = world
    admin_rows = _call(engine, w.admin, w.tenant, STORAGE)
    assert {row.project_id for row in admin_rows} == {w.project_a}
    with owner_engine.begin() as connection:
        builtin = connection.execute(
            text(
                "SELECT id FROM role_definitions WHERE builtin AND key = 'tenant_admin' "
                "AND scope = 'tenant' AND tenant_id IS NULL"
            )
        ).scalar_one()
        add_tenant_grant(connection, w.tenant, builtin, user=w.stranger)
    assert {row.project_id for row in _call(engine, w.stranger, w.tenant, STORAGE)} == {w.project_a}


def test_a_restricted_document_is_left_out_as_it_is_for_the_caller(
    engine: Engine, owner_engine: Engine, world: ProjectReadWorld, manager: dict, assets: dict
) -> None:
    w = world
    dimension, key, tuple_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO access_dimensions(id, tenant_id, project_id, kind, key, name) "
                "VALUES (:d, :t, :p, 'scope', 'k', 'k')"
            ),
            {"d": dimension, "t": w.tenant, "p": w.project_a},
        )
        connection.execute(
            text(
                "INSERT INTO access_keys(id, tenant_id, project_id, dimension_id, value, name) "
                "VALUES (:k, :t, :p, :d, 'v', 'v')"
            ),
            {"k": key, "t": w.tenant, "p": w.project_a, "d": dimension},
        )
        tuple_id = connection.execute(
            text("SELECT lodge_intern_access_tuple(:p, CAST(:scopes AS jsonb), ARRAY[]::uuid[])"),
            {
                "p": w.project_a,
                "scopes": f'[{{"dimension_id": "{dimension}", "acceptable_keys": ["{key}"]}}]',
            },
        ).scalar_one()
        connection.execute(
            text("UPDATE documents SET own_access_tuple_id = :t WHERE id = :id"),
            {"t": tuple_id, "id": assets["restricted"]},
        )
    rows = _call(engine, w.stranger, w.tenant, STORAGE)
    assert (rows[0].document_count, rows[0].document_chunks) == (1, 3)


def test_the_asset_health_report_counts_documents_per_project(
    engine: Engine, world: ProjectReadWorld, manager: dict, assets: dict
) -> None:
    w = world
    summary = _call(engine, w.stranger, w.tenant, SUMMARY)
    documents = [row for row in summary if row.kind == "document"]
    assert [(row.project_id, row.total, row.unknown) for row in documents] == [(w.project_a, 2, 2)]
    exceptions = _call(engine, w.stranger, w.tenant, EXCEPTIONS)
    assert {row.asset_name for row in exceptions if row.kind == "document"} == {
        "Doc doc_a",
        "Doc restricted",
    }
    assert w.foreign not in {row.project_id for row in summary + exceptions}


def test_the_project_list_counts_assets_without_project_membership(
    engine: Engine, world: ProjectReadWorld, manager: dict, assets: dict
) -> None:
    w = world
    rows = _call(
        engine, w.stranger, w.tenant, "SELECT * FROM public.lodge_admin_project_asset_counts()"
    )
    counts = {row.project_id: (row.active_count, row.archived_count) for row in rows}
    assert counts[w.project_a] == (2, 0)
    assert w.foreign not in counts
    with pytest.raises(DBAPIError):
        _call(engine, w.member, w.tenant, "SELECT * FROM public.lodge_admin_project_asset_counts()")


def test_a_tenant_administrator_role_reads_every_project_of_its_tenant(
    owner_engine: Engine, world: ProjectReadWorld
) -> None:
    w = world
    with owner_engine.begin() as connection:
        builtin = connection.execute(
            text(
                "SELECT id FROM role_definitions WHERE builtin AND key = 'tenant_admin' "
                "AND scope = 'tenant' AND tenant_id IS NULL"
            )
        ).scalar_one()
        add_tenant_grant(connection, w.tenant, builtin, user=w.stranger)
        reads = readable_projects(connection, w.stranger)
    assert reads == {w.project_a, w.project_b, w.project_c}
    with owner_engine.begin() as connection:
        connection.execute(
            text("DELETE FROM tenant_role_grants WHERE user_id = :u"), {"u": w.stranger}
        )
        assert readable_projects(connection, w.stranger) == set()
