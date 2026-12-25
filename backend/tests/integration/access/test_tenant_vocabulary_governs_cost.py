"""A project that shares another project's tuples checks them at the cost it had before 0830."""

# ruff: noqa: F811
from __future__ import annotations

import time
import uuid

from alembic import command
from sqlalchemy import text
from sqlmodel import Session

from backend.tests.support import tenant_vocabulary as tv
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401
from backend.tests.support.historical_access import at_access_revision, migration_config

_TUPLES = 4000
# Best of five runs, as in the refresh test: noise at this shape is about 10%.
_RUNS = 5
_TOLERANCE = 1.25
_SLACK_SECONDS = 0.005
_TABLES = ("access_dimensions", "access_keys", "access_tuples", "documents")


def _seed(owner_engine):
    """P2 shares P1's dimension and reuses its tuples; one person is cleared for all of them."""
    world = tv.build_world(owner_engine, ("p1", "p2"))
    p1, p2, tenant = world.projects["p1"], world.projects["p2"], world.tenant
    person = world.people["alice"]
    dimension = uuid.uuid4()
    with Session(owner_engine) as session:
        for table in _TABLES:
            session.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
        session.execute(
            text(
                "INSERT INTO access_dimensions(id, tenant_id, project_id, kind, key, name) "
                "VALUES (:d, :t, :p, 'marking', 'gov', 'Gov')"
            ),
            {"d": dimension, "t": tenant, "p": p1},
        )
        session.execute(
            text(
                "INSERT INTO access_keys(id, tenant_id, project_id, dimension_id, value, name) "
                "SELECT md5('k' || i)::uuid, :t, :p, :d, 'k' || i, 'k' || i "
                "FROM generate_series(1, :n) i"
            ),
            {"d": dimension, "t": tenant, "p": p1, "n": _TUPLES},
        )
        session.execute(
            text(
                "INSERT INTO access_tuples(id, tenant_id, project_id, scope_requirements, "
                "markings, fingerprint) SELECT md5('t' || i)::uuid, :t, :p, '[]', "
                "ARRAY[md5('k' || i)::uuid], md5('f' || i) FROM generate_series(1, :n) i"
            ),
            {"t": tenant, "p": p1, "n": _TUPLES},
        )
        session.execute(
            text(
                "INSERT INTO access_dimension_names(tenant_id, project_id, name, dimension_id) "
                "VALUES (:t, :p, 'gov', :d)"
            ),
            {"t": tenant, "p": p2, "d": dimension},
        )
        session.execute(
            text("INSERT INTO lodge_private.access_shared_tuple_projects(project_id) VALUES (:p)"),
            {"p": p2},
        )
        session.execute(
            text(
                "INSERT INTO principal_visible_tuples(tenant_id, project_id, principal_kind, "
                "principal_id, tuple_id) SELECT tenant_id, project_id, 'user', :u, id "
                "FROM access_tuples"
            ),
            {"u": person.principal_id},
        )
        session.commit()
        for table in _TABLES:
            session.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))
        for table in (*_TABLES, "principal_visible_tuples"):
            session.execute(text(f"ANALYZE {table}"))
        session.commit()
    return world


def _best_seconds(engine, world, statement: str) -> float:
    best = float("inf")
    for _ in range(_RUNS):
        with Session(engine) as session:
            tv.act_as(session, world.tenant, world.people["alice"])
            started = time.perf_counter()
            session.execute(text(statement), {"p": world.projects["p2"]})
            best = min(best, time.perf_counter() - started)
    return best


_CHECKS = {
    "unrestricted access": "SELECT lodge_project_unrestricted_access(:p)",
    "has tuples": "SELECT lodge_project_has_access_tuples(:p)",
    "record policy": "SELECT count(*) FROM documents WHERE project_id = :p",
}


@at_access_revision("0829")
def test_checking_a_project_that_shares_tuples_costs_what_it_did_before_the_partner_revision(
    engine,
    owner_engine,
    access_fixture,  # noqa: F811
):
    world = _seed(owner_engine)
    before = {name: _best_seconds(engine, world, sql) for name, sql in _CHECKS.items()}
    command.upgrade(migration_config(owner_engine), "0830")
    after = {name: _best_seconds(engine, world, sql) for name, sql in _CHECKS.items()}
    for name, seconds in after.items():
        assert seconds <= before[name] * _TOLERANCE + _SLACK_SECONDS, (name, before, after)
    with Session(engine) as session:
        tv.act_as(session, world.tenant, world.people["alice"])
        # The person is cleared for every tuple, so the project reads as unrestricted to them.
        assert session.scalar(
            text("SELECT lodge_project_unrestricted_access(:p)"), {"p": world.projects["p2"]}
        )
