"""Whoever the application lets open a project is in ``principal_readable_projects``.

``resolve_project_authz`` is what ``verify_project_capability`` asks. For every
person and project of a tenant that has each kind of access, the stored table
must agree with it: a missing row would lock a legitimate reader out of
records, and an extra one would open a project to someone the application
refuses. The same comparison runs after every kind of change to the inputs,
so the triggers keep the table equal to the resolver, not only the backfill.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlmodel import Session

from backend.core.auth.base import AuthUser
from backend.core.authz.memo import invalidate_project_authz
from backend.core.authz.resolver import resolve_project_authz
from backend.tests.support.project_read_world import (
    ProjectReadWorld,
    add_group,
    add_group_project_role,
    add_member,
    add_project,
    add_tenant_grant,
    add_user,
    project_read_world,
    readable_projects,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def world(owner_engine: Engine) -> Iterator[ProjectReadWorld]:
    with project_read_world(owner_engine) as built:
        yield built


def _resolver_readable(owner_engine: Engine, w: ProjectReadWorld) -> dict[uuid.UUID, set]:
    """The projects each person opens, as the application's own resolver answers."""
    invalidate_project_authz()
    answers: dict[uuid.UUID, set[uuid.UUID]] = {}
    with Session(owner_engine) as session:
        for user in w.people:
            row = session.execute(
                text("SELECT is_admin, tenant_id FROM users WHERE id = :id"), {"id": user}
            ).one_or_none()
            if row is None:
                answers[user] = set()
                continue
            caller = AuthUser(
                user_id=str(user),
                email=f"projread-{user}@test.local",
                display_name="Reader",
                is_admin=row.is_admin,
                tenant_id=row.tenant_id,
            )
            answers[user] = {
                project
                for project in _all_projects(session, w)
                if (authz := resolve_project_authz(session, project, caller)) is not None
                and authz.can("project.read")
            }
    return answers


def _all_projects(session: Session, w: ProjectReadWorld) -> list[uuid.UUID]:
    return list(
        session.execute(
            text("SELECT id FROM projects WHERE id = ANY(:ids)"), {"ids": w.projects}
        ).scalars()
    )


def _stored(owner_engine: Engine, w: ProjectReadWorld) -> dict[uuid.UUID, set]:
    with owner_engine.connect() as connection:
        return {user: readable_projects(connection, user) & set(w.projects) for user in w.people}


def assert_equivalent(owner_engine: Engine, w: ProjectReadWorld) -> None:
    resolver = _resolver_readable(owner_engine, w)
    stored = _stored(owner_engine, w)
    assert stored == resolver, {
        user: {
            "stored_only": stored[user] - resolver[user],
            "resolver_only": resolver[user] - stored[user],
        }
        for user in w.people
        if stored[user] != resolver[user]
    }


def test_each_kind_of_access_is_stored_and_nothing_else(
    owner_engine: Engine, world: ProjectReadWorld
) -> None:
    w = world
    assert_equivalent(owner_engine, w)
    stored = _stored(owner_engine, w)
    everything_of_the_tenant = {w.project_a, w.project_b, w.project_c, w.legacy}
    assert stored[w.owner] == set(w.projects) - {w.foreign}
    assert stored[w.admin] == set(w.projects) - {w.foreign}
    assert stored[w.member] == {w.project_a}
    assert stored[w.group_member] == {w.project_b}
    assert stored[w.tenant_role_holder] == everything_of_the_tenant - {w.legacy}
    assert stored[w.tenant_group_member] == everything_of_the_tenant - {w.legacy}
    assert stored[w.member_without_read] == set()
    assert stored[w.stranger] == set()
    assert stored[w.foreign_member] == set()


def _remove_membership(c: Connection, w: ProjectReadWorld) -> None:
    c.execute(text("DELETE FROM project_members WHERE user_id = :u"), {"u": w.member})


def _remove_from_group(c: Connection, w: ProjectReadWorld) -> None:
    c.execute(text("DELETE FROM group_members WHERE user_id = :u"), {"u": w.group_member})


def _remove_group_grant(c: Connection, w: ProjectReadWorld) -> None:
    c.execute(text("DELETE FROM project_group_members WHERE group_id = :g"), {"g": w.group})


def _remove_tenant_grants(c: Connection, w: ProjectReadWorld) -> None:
    c.execute(text("DELETE FROM tenant_role_grants WHERE tenant_id = :t"), {"t": w.tenant})


def _drop_tenant_group_member(c: Connection, w: ProjectReadWorld) -> None:
    c.execute(text("DELETE FROM group_members WHERE user_id = :u"), {"u": w.tenant_group_member})


def _role_stops_reading(c: Connection, w: ProjectReadWorld) -> None:
    c.execute(
        text(
            "UPDATE role_definitions SET capabilities = '[\"asset.read.metadata\"]'::jsonb, "
            "grants_project_read = false WHERE id = ANY(:ids)"
        ),
        {"ids": [w.reading_role, w.tenant_role]},
    )


def _role_starts_reading(c: Connection, w: ProjectReadWorld) -> None:
    c.execute(
        text(
            "UPDATE role_definitions SET capabilities = '[\"project.read\"]'::jsonb, "
            "grants_project_read = true WHERE id = :id"
        ),
        {"id": w.blind_role},
    )


def _member_changes_role(c: Connection, w: ProjectReadWorld) -> None:
    c.execute(
        text("UPDATE project_members SET role_id = :r WHERE user_id = :u"),
        {"r": w.blind_role, "u": w.member},
    )


def _administrator_demoted(c: Connection, w: ProjectReadWorld) -> None:
    c.execute(text("UPDATE users SET is_admin = false WHERE id = :u"), {"u": w.admin})


def _stranger_promoted(c: Connection, w: ProjectReadWorld) -> None:
    c.execute(text("UPDATE users SET is_admin = true WHERE id = :u"), {"u": w.stranger})


def _stranger_moves_tenant(c: Connection, w: ProjectReadWorld) -> None:
    c.execute(text("UPDATE users SET is_admin = true WHERE id = :u"), {"u": w.stranger})
    c.execute(
        text("UPDATE users SET tenant_id = :t WHERE id = :u"),
        {"t": w.other_tenant, "u": w.stranger},
    )


def _project_changes_owner(c: Connection, w: ProjectReadWorld) -> None:
    c.execute(
        text("UPDATE projects SET owner_id = :u WHERE id = :p"), {"u": w.stranger, "p": w.project_a}
    )


def _project_changes_tenant(c: Connection, w: ProjectReadWorld) -> None:
    # A project move carries its memberships to the new tenant.
    for table in ("projects", "project_members"):
        key = "id" if table == "projects" else "project_id"
        c.execute(
            text(f"UPDATE {table} SET tenant_id = :t WHERE {key} = :p"),
            {"t": w.other_tenant, "p": w.project_a},
        )


def _new_project(c: Connection, w: ProjectReadWorld) -> None:
    add_project(c, uuid.uuid4(), w.tenant, w.stranger)


def _person_deleted(c: Connection, w: ProjectReadWorld) -> None:
    c.execute(text("DELETE FROM users WHERE id = :u"), {"u": w.member})


def _project_deleted(c: Connection, w: ProjectReadWorld) -> None:
    c.execute(text("DELETE FROM projects WHERE id = :p"), {"p": w.project_b})


def _new_access(c: Connection, w: ProjectReadWorld) -> None:
    add_member(c, w.project_b, w.stranger, w.viewer_role, w.tenant)
    add_group(c, uuid.uuid4(), w.tenant, [w.stranger])
    add_group_project_role(c, w.project_c, w.group, w.reading_role, w.tenant)
    add_tenant_grant(c, w.tenant, w.tenant_role, user=w.member_without_read)


def _new_administrator(c: Connection, w: ProjectReadWorld) -> None:
    add_user(c, uuid.uuid4(), w.tenant, admin=True)
    add_user(c, uuid.uuid4(), None, admin=True)


_CHANGES: dict[str, Callable[[Connection, ProjectReadWorld], None]] = {
    "member removed": _remove_membership,
    "group member removed": _remove_from_group,
    "group grant removed": _remove_group_grant,
    "tenant grants removed": _remove_tenant_grants,
    "tenant group member removed": _drop_tenant_group_member,
    "roles stop reading": _role_stops_reading,
    "role starts reading": _role_starts_reading,
    "member changes role": _member_changes_role,
    "administrator demoted": _administrator_demoted,
    "person promoted": _stranger_promoted,
    "person moves tenant": _stranger_moves_tenant,
    "project changes owner": _project_changes_owner,
    "project changes tenant": _project_changes_tenant,
    "project created": _new_project,
    "person deleted": _person_deleted,
    "project deleted": _project_deleted,
    "access added every way": _new_access,
    "administrators created": _new_administrator,
}


@pytest.mark.parametrize("change", sorted(_CHANGES))
def test_the_table_follows_every_change_to_what_decides_access(
    owner_engine: Engine, world: ProjectReadWorld, change: str
) -> None:
    with owner_engine.begin() as connection:
        _CHANGES[change](connection, world)
    assert_equivalent(owner_engine, world)


def test_a_rolled_back_change_leaves_the_table_alone(
    owner_engine: Engine, world: ProjectReadWorld
) -> None:
    before = _stored(owner_engine, world)
    with owner_engine.connect() as connection:
        with connection.begin() as transaction:
            _remove_membership(connection, world)
            _new_access(connection, world)
            transaction.rollback()
    assert _stored(owner_engine, world) == before
    assert_equivalent(owner_engine, world)


def test_a_full_reconcile_changes_nothing_and_repairs_a_stale_row(
    owner_engine: Engine, world: ProjectReadWorld
) -> None:
    before = _stored(owner_engine, world)
    with owner_engine.begin() as connection:
        connection.execute(text("SELECT lodge_private.sync_readable_projects(NULL, NULL)"))
    assert _stored(owner_engine, world) == before
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO principal_readable_projects (tenant_id, principal_kind, "
                "principal_id, project_id) VALUES (:t, 'user', :u, :p)"
            ),
            {"t": world.tenant, "u": str(world.stranger), "p": world.project_a},
        )
        connection.execute(
            text("DELETE FROM principal_readable_projects WHERE principal_id = :u"),
            {"u": str(world.member)},
        )
    assert _stored(owner_engine, world) != before
    with owner_engine.begin() as connection:
        connection.execute(text("SELECT lodge_private.sync_readable_projects(NULL, NULL)"))
    assert_equivalent(owner_engine, world)
