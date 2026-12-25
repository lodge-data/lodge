"""A project that reuses another project's tuple is governed by it, and cannot be cut away."""

# ruff: noqa: F811
from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access.admin_writes import authorize_admin_read
from backend.modules.projects.tenant_reassignment import (
    ProjectReassignmentError,
    reassign_project_tenant,
)
from backend.tests.integration.access.test_tenant_vocabulary_unify import (
    _administrator,
    _unify,
    world,  # noqa: F401 - fixture
)
from backend.tests.support import tenant_vocabulary as tv
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401

_SHARED = "SELECT count(*) FROM lodge_private.access_shared_tuple_projects WHERE project_id=:p"


@pytest.fixture
def united(owner_engine, world):
    """P1 and P3 share one ``pii`` dimension; P3 has no tuple of its own."""
    with Session(owner_engine) as session:
        tv.add_dimension(
            session, world, "p3", "pii", "marking", {"restricted": False, "extra": False}
        )
        tv.add_dimension(session, world, "p3", "team", "scope", {"red": False})
        session.commit()
    actor = _administrator(world, owner_engine, projects=("p1", "p3"))
    _unify(owner_engine, world, actor, survivor="p1", others=("p3",))
    return world


def _as(session: Session, world, person: str, *projects: str) -> None:
    """Act as ``person`` with the read receipts the runtime role needs to see access rows."""
    principal = world.people[person]
    tv.act_as(session, world.tenant, principal)
    for project in projects:
        authorize_admin_read(session, world.projects[project], uuid.UUID(principal.principal_id))


def test_interning_another_projects_tuple_records_that_the_project_shares(
    engine, owner_engine, united
):
    world = united
    key = world.keys["p1.pii.restricted"]
    with Session(engine) as session:
        _as(session, world, "carol", "p1", "p3")
        reused = session.scalar(
            text("SELECT lodge_intern_access_tuple(:p, '[]'::jsonb, CAST(:m AS uuid[]))"),
            {"p": world.projects["p3"], "m": [str(key)]},
        )
        assert reused == world.tuples["p1-restricted"]
        session.commit()
    with Session(owner_engine) as session:
        assert session.scalar(
            text(_SHARED),
            {"p": world.projects["p3"]},
        )
    with Session(engine) as session:
        _as(session, world, "carol")
        # Carol holds nothing, so a project governed by the restricted tuple is not open to her.
        assert not session.scalar(
            text("SELECT lodge_project_unrestricted_access(:p)"), {"p": world.projects["p3"]}
        )


def test_the_note_cannot_mark_a_project_that_shares_nothing(engine, owner_engine, united):
    world = united
    with Session(engine) as session:
        _as(session, world, "carol")
        session.execute(
            text("SELECT lodge_access_note_tuple_use(:p, :t)"),
            {"p": world.projects["p2"], "t": world.tuples["p2-blue"]},
        )
        session.commit()
    with Session(owner_engine) as session:
        assert not session.scalar(
            text(_SHARED),
            {"p": world.projects["p2"]},
        )


def _target_tenant(owner_engine) -> uuid.UUID:
    target = uuid.uuid4()
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants(id,name,slug,display_name,status,settings_json,"
                "created_at,updated_at) VALUES "
                "(:id,'Destination',:slug,'Destination','active','{}',now(),now())"
            ),
            {"id": target, "slug": str(target)},
        )
    return target


@pytest.mark.parametrize("moved", ["p1", "p3"])
def test_a_project_that_shares_vocabulary_cannot_change_tenant(owner_engine, united, moved):
    target = _target_tenant(owner_engine)
    try:
        with Session(owner_engine) as session:
            with pytest.raises(ProjectReassignmentError, match="shares access"):
                reassign_project_tenant(
                    session, project_id=united.projects[moved], target_tenant_id=target
                )
            session.rollback()
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text("DELETE FROM tenants WHERE id=:id"), {"id": target})


def test_a_project_that_shares_nothing_still_moves(owner_engine, world):
    target = _target_tenant(owner_engine)
    try:
        with Session(owner_engine) as session:
            reassign_project_tenant(
                session, project_id=world.projects["p3"], target_tenant_id=target
            )
            session.rollback()
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text("DELETE FROM tenants WHERE id=:id"), {"id": target})


def test_the_scope_guard_watches_a_changed_project_or_tenant(owner_engine, world):
    with owner_engine.connect() as connection:
        columns = connection.scalars(
            text(
                "SELECT pg_get_triggerdef(t.oid) FROM pg_trigger t "
                "WHERE t.tgname = 'lodge_access_tuple_scope'"
            )
        ).all()
    assert columns
    assert all("project_id" in definition.split(" ON ")[0] for definition in columns)
    assert any("tenant_id" in definition.split(" ON ")[0] for definition in columns), (
        "a changed tenant must be checked too"
    )


def _keys_seen(engine, world, reader: str, dimension: uuid.UUID) -> list[str]:
    """What the runtime role lists after the API's own project check for ``reader``."""
    from types import SimpleNamespace

    from backend.api.admin_access.common import require_project
    from backend.modules.permissions.data_access import vocabulary

    person = world.people["alice"]
    with Session(engine) as session:
        _as(session, world, "alice")
        require_project(
            session,
            world.tenant,
            world.projects[reader],
            SimpleNamespace(user_id=person.principal_id),
        )
        vocabulary.get_dimension(session, world.projects[reader], dimension)
        return sorted(
            k.value for k in vocabulary.list_keys(session, world.projects[reader], dimension)
        )


def test_each_project_reads_the_whole_combined_dimension(engine, united):
    """Rows owned by the other project stay visible: the owner of the dimension sees keys
    the other project made, and the other project sees the dimension at all."""
    world = united
    shared = world.dimensions["p1.pii"]
    assert _keys_seen(engine, world, "p1", shared) == ["extra", "general", "restricted"]
    assert _keys_seen(engine, world, "p3", shared) == ["extra", "general", "restricted"]


def test_partners_are_named_only_within_the_callers_organization(engine, owner_engine, united):
    world = united
    other = tv.build_world(owner_engine, ("q1",))
    try:
        with Session(engine) as session:
            _as(session, world, "alice")
            mine = set(
                session.scalars(
                    text("SELECT lodge_access_vocabulary_partners(:p)"),
                    {"p": world.projects["p3"]},
                )
            )
            foreign = list(
                session.scalars(
                    text("SELECT lodge_access_vocabulary_partners(:p)"), {"p": other.projects["q1"]}
                )
            )
        assert mine == {world.projects["p1"]}
        assert foreign == []
    finally:
        tv.clean(owner_engine, other)


def test_the_sharing_probes_say_false_for_a_project_of_another_organization(
    engine, owner_engine, united
):
    world = united
    other = tv.build_world(owner_engine, ("q1",))
    foreign = other.projects["q1"]
    try:
        with Session(owner_engine) as session:
            # The foreign project really is on the shared list.
            session.execute(
                text(
                    "INSERT INTO lodge_private.access_shared_tuple_projects(project_id) VALUES (:p)"
                ),
                {"p": foreign},
            )
            session.commit()
        with Session(engine) as session:
            tv.act_as(session, world.tenant)
            shares = "SELECT lodge_access_project_shares_vocabulary(:p)"
            assert not session.scalar(text(shares), {"p": foreign})
            assert not session.scalar(
                text("SELECT lodge_access_project_governs(:t, :other, :p)"),
                {"t": other.tenant, "other": world.projects["p1"], "p": foreign},
            )
            assert session.scalar(text(shares), {"p": world.projects["p3"]})
    finally:
        with owner_engine.begin() as connection:
            connection.execute(
                text("DELETE FROM lodge_private.access_shared_tuple_projects WHERE project_id=:p"),
                {"p": foreign},
            )
        tv.clean(owner_engine, other)
