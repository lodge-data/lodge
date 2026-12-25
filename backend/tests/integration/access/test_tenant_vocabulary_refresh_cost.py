"""Refreshing a person who holds thousands of keys costs what it did before the vocabulary."""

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
# Best of five runs: measured run-to-run noise at this shape is about 10%, so 25% (plus 5 ms
# for the timer) separates noise from a real regression, which was 20x.
_RUNS = 5
_TOLERANCE = 1.25
_SLACK_SECONDS = 0.005
_ACCESS_TABLES = ("access_dimensions", "access_keys", "access_tuples", "access_principal_grants")


def _seed(owner_engine) -> tuple[uuid.UUID, str]:
    """One project, scope tuples that each need one key, one person holding every key."""
    world = tv.build_world(owner_engine, ("p1",))
    project, tenant = world.projects["p1"], world.tenant
    dimension = uuid.uuid4()
    with Session(owner_engine) as session:
        # The rows are valid by construction; skipping the per-row visibility triggers
        # keeps seeding linear, and the refresh under test recomputes everything.
        for table in _ACCESS_TABLES:
            session.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
        session.execute(
            text(
                "INSERT INTO access_dimensions(id, tenant_id, project_id, kind, key, name) "
                "VALUES (:d, :t, :p, 'scope', 'shape', 'Shape')"
            ),
            {"d": dimension, "t": tenant, "p": project},
        )
        session.execute(
            text(
                "INSERT INTO access_keys(id, tenant_id, project_id, dimension_id, value, name) "
                "SELECT md5('k' || i)::uuid, :t, :p, :d, 'k' || i, 'k' || i "
                "FROM generate_series(1, :n) i"
            ),
            {"d": dimension, "t": tenant, "p": project, "n": _TUPLES},
        )
        session.execute(
            text(
                "INSERT INTO access_tuples(id, tenant_id, project_id, scope_requirements, "
                "markings, fingerprint) SELECT md5('t' || i)::uuid, :t, :p, "
                "jsonb_build_array(jsonb_build_object('dimension_id', CAST(:d AS text), "
                "'acceptable_keys', jsonb_build_array(md5('k' || i)::uuid::text))), '{}', "
                "md5('f' || i) FROM generate_series(1, :n) i"
            ),
            {"d": dimension, "t": tenant, "p": project, "n": _TUPLES},
        )
        session.execute(
            text(
                "INSERT INTO access_principal_grants(tenant_id, project_id, principal_kind, "
                "principal_id, key_id, source_kind, source_id) SELECT :t, :p, 'user', 'holder', "
                "md5('k' || i)::uuid, 'direct', md5('s' || i)::uuid FROM generate_series(1, :n) i"
            ),
            {"t": tenant, "p": project, "n": _TUPLES},
        )
        session.commit()
        for table in _ACCESS_TABLES:
            session.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))
        session.commit()
    return project, "holder"


def _best_seconds(owner_engine, statement: str, params: dict) -> float:
    with owner_engine.connect() as connection:
        for table in _ACCESS_TABLES:
            connection.execute(text(f"ANALYZE {table}"))
        connection.commit()
        best = float("inf")
        for _ in range(_RUNS):
            started = time.perf_counter()
            connection.execute(text(statement), params)
            best = min(best, time.perf_counter() - started)
            connection.rollback()
    return best


@at_access_revision("0827")
def test_refreshing_a_person_with_thousands_of_grants_does_not_blow_up(
    engine,
    owner_engine,
    access_fixture,  # noqa: F811
):
    project, principal = _seed(owner_engine)
    refresh = "SELECT lodge_refresh_access_visibility(:p, 'user', :u)"
    # A grant change recomputes the person's visibility through the same function.
    change = (
        "INSERT INTO access_principal_grants(tenant_id, project_id, principal_kind, "
        "principal_id, key_id, source_kind, source_id) SELECT tenant_id, project_id, 'user', :u, "
        "id, 'direct', gen_random_uuid() FROM access_keys WHERE project_id = :p "
        "AND id NOT IN (SELECT key_id FROM access_principal_grants WHERE principal_id = :u) "
        "LIMIT 1"
    )
    # The person holds every key, so add a key they lack for the grant change.
    with Session(owner_engine) as session:
        session.execute(
            text(
                "DELETE FROM access_principal_grants "
                "WHERE principal_id = :u AND key_id = md5('k1')::uuid"
            ),
            {"u": principal},
        )
        session.commit()
    params = {"p": project, "u": principal}
    before = {
        "refresh": _best_seconds(owner_engine, refresh, params),
        "grant change": _best_seconds(owner_engine, change, params),
    }
    command.upgrade(migration_config(owner_engine), "0829")
    after = {
        "refresh": _best_seconds(owner_engine, refresh, params),
        "grant change": _best_seconds(owner_engine, change, params),
    }
    for name, seconds in after.items():
        assert seconds <= before[name] * _TOLERANCE + _SLACK_SECONDS, (name, before, after)
    with owner_engine.begin() as connection:
        connection.execute(
            text("SELECT lodge_refresh_access_visibility(:p, 'user', :u)"),
            {"p": project, "u": principal},
        )
        # The person holds every key but one, so every other tuple is visible whichever path ran.
        assert (
            connection.scalar(
                text(
                    "SELECT count(*) FROM principal_visible_tuples "
                    "WHERE project_id = :p AND principal_id = :u"
                ),
                {"p": project, "u": principal},
            )
            == _TUPLES - 1
        )
