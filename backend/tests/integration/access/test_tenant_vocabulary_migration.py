"""The tenant-vocabulary migration changes names and constraints, never visibility."""

from __future__ import annotations

import uuid

from alembic import command
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlmodel import Session

from backend.modules.permissions.data_access import dimension_names, vocabulary
from backend.tests.support import tenant_vocabulary as tv
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401
from backend.tests.support.historical_access import at_access_revision, migration_config
from backend.tests.support.tenant_vocabulary import PEOPLE

_DEFINITIONS = (
    "SELECT n.nspname || '.' || p.proname || '(' || pg_get_function_identity_arguments(p.oid) "
    "|| ')', md5(pg_get_functiondef(p.oid)) FROM pg_proc p JOIN pg_namespace n "
    "ON n.oid = p.pronamespace WHERE n.nspname IN ('public', 'lodge_private') "
    "AND p.prokind = 'f' ORDER BY 1"
)
_POLICIES = (
    "SELECT tablename || '.' || policyname, md5(coalesce(qual, '') || coalesce(with_check, '')) "
    "FROM pg_policies WHERE schemaname IN ('public', 'lodge_private') ORDER BY 1"
)


def _seed(owner_engine) -> tv.World:
    """Three projects with markings, a sealed key, a shared name and several grants."""
    world = tv.build_world(owner_engine)
    with Session(owner_engine) as session:
        tv.add_dimension(
            session, world, "p1", "athlete", "scope", {"first": False, "second": False}
        )
        tv.add_dimension(
            session, world, "p1", "pii", "marking", {"restricted": True, "general": False}
        )
        tv.add_dimension(session, world, "p2", "athlete", "scope", {"x": False})
        tv.add_dimension(session, world, "p2", "pii", "marking", {"restricted": False})
        tv.add_dimension(session, world, "p3", "ops", "scope", {"a": False})
        tv.require(session, world, "p1", "p1-first", scope=("athlete", "first"))
        tv.require(session, world, "p1", "p1-second", scope=("athlete", "second"))
        tv.require(
            session, world, "p1", "p1-secret", scope=("athlete", "first"), marking="pii.restricted"
        )
        tv.require(session, world, "p2", "p2-x", scope=("athlete", "x"))
        tv.require(session, world, "p2", "p2-pii", marking="pii.restricted")
        tv.require(session, world, "p3", "p3-a", scope=("ops", "a"))
        tv.grant(session, world, "alice", "p1", keys=("athlete.first", "pii.restricted"))
        tv.grant(session, world, "alice", "p2", keys=("athlete.x",))
        tv.grant(session, world, "bob", "p2", keys=("pii.restricted",))
        tv.grant(session, world, "bob", "p1", keys=("athlete.second",))
        tv.grant(session, world, "carol", "p3", dimensions=("ops",))
        session.commit()
    return world


def _snapshot(engine, query: str) -> dict[str, str]:
    with engine.connect() as connection:
        return {name: digest for name, digest in connection.execute(text(query))}


@at_access_revision("0821")
def test_every_persons_visible_records_survive_the_migration(
    engine,
    owner_engine,
    access_fixture,  # noqa: F811
):
    world = _seed(owner_engine)
    before = tv.everyone_sees(owner_engine, world)
    assert before["alice"] >= {"p1-first", "p1-secret", "p2-x", "p1-open", "p2-open"}
    assert "p2-pii" not in before["alice"] and "p2-pii" in before["bob"]
    assert before == {p: tv.modelled_documents(owner_engine, world, p) for p in PEOPLE}

    command.upgrade(migration_config(owner_engine), "0829")

    assert tv.everyone_sees(owner_engine, world) == before
    assert before == {p: tv.modelled_documents(owner_engine, world, p) for p in PEOPLE}
    with Session(owner_engine) as session:
        # Nothing is lost: every dimension, key and tuple is the same row it was.
        for label, identifier in world.dimensions.items():
            project = label.split(".")[0]
            stored = session.scalar(
                text("SELECT key FROM access_dimensions WHERE id=:i"), {"i": identifier}
            )
            assert stored == f"{world.projects[project]}/{label.split('.')[1]}"
        assert session.scalar(
            text("SELECT count(*) FROM access_keys WHERE id = ANY(:k)"),
            {"k": list(world.keys.values())},
        ) == len(world.keys)
        assert session.scalar(
            text("SELECT count(*) FROM access_tuples WHERE id = ANY(:t)"),
            {"t": list(world.tuples.values())},
        ) == len(set(world.tuples.values()))
        # Both projects keep resolving "athlete" to their own dimension.
        for project in ("p1", "p2"):
            assert (
                dimension_names.resolve_dimension(session, world.projects[project], "athlete")
                == world.dimensions[f"{project}.athlete"]
            )
    tv.clean(owner_engine, world)


@at_access_revision("0821")
def test_up_down_up_leaves_identical_functions_and_policies(
    engine,
    owner_engine,
    access_fixture,  # noqa: F811
):
    config = migration_config(owner_engine)
    command.upgrade(config, "0827")
    functions_before = _snapshot(owner_engine, _DEFINITIONS)
    policies_before = _snapshot(owner_engine, _POLICIES)
    command.upgrade(config, "0829")
    functions_after = _snapshot(owner_engine, _DEFINITIONS)
    policies_after = _snapshot(owner_engine, _POLICIES)
    assert functions_after != functions_before
    command.downgrade(config, "0827")
    assert _snapshot(owner_engine, _DEFINITIONS) == functions_before
    assert _snapshot(owner_engine, _POLICIES) == policies_before
    command.upgrade(config, "0829")
    assert _snapshot(owner_engine, _DEFINITIONS) == functions_after
    assert _snapshot(owner_engine, _POLICIES) == policies_after


@at_access_revision("0821")
def test_downgrade_refuses_a_vocabulary_shared_across_projects(
    engine,
    owner_engine,
    access_fixture,  # noqa: F811
):
    world = _seed(owner_engine)
    config = migration_config(owner_engine)
    command.upgrade(config, "0829")
    with Session(owner_engine) as session:
        session.execute(
            text(
                "UPDATE access_dimension_names SET dimension_id=:d "
                "WHERE project_id=:p AND name='ops'"
            ),
            {"d": world.dimensions["p1.athlete"], "p": world.projects["p3"]},
        )
        session.commit()
    try:
        command.downgrade(config, "0828")
    except Exception as exc:  # noqa: BLE001 - alembic wraps the refusal
        assert "Restore the database from a backup" in str(exc)
    else:
        raise AssertionError("a shared vocabulary cannot be downgraded")
    with Session(owner_engine) as session:
        session.execute(
            text(
                "UPDATE access_dimension_names SET dimension_id=:d "
                "WHERE project_id=:p AND name='ops'"
            ),
            {"d": world.dimensions["p3.ops"], "p": world.projects["p3"]},
        )
        session.commit()
    tv.clean(owner_engine, world)


def test_projects_resolve_names_and_keep_their_own_dimensions(owner_engine, access_fixture):  # noqa: F811
    world = _seed(owner_engine)
    try:
        with Session(owner_engine) as session:
            p1, p2 = world.projects["p1"], world.projects["p2"]
            assert dimension_names.project_names(session, p1) == {
                "athlete": world.dimensions["p1.athlete"],
                "pii": world.dimensions["p1.pii"],
            }
            assert (
                dimension_names.resolve_dimension(session, p2, "pii") == world.dimensions["p2.pii"]
            )
            assert dimension_names.resolve_dimension(session, p2, "ops") is None
            assert (
                dimension_names.resolve_key(session, p1, "pii", "restricted")
                == world.keys["p1.pii.restricted"]
            )
            # The list a project sees names its dimensions the way the project does.
            listed = {item.key: item for item in vocabulary.list_dimensions(session, p1)}
            assert set(listed) == {"athlete", "pii"}
            assert listed["pii"].tenant_key == f"{p1}/pii" and listed["pii"].qualified
            # A new dimension is private to its project and may reuse another project's name.
            p3 = world.projects["p3"]
            created = vocabulary.create_dimension(
                session, p3, kind="scope", key="athlete", name="Athlete"
            )
            assert created.tenant_key == f"{p3}/athlete" and created.key == "athlete"
            try:
                vocabulary.create_dimension(session, p3, kind="scope", key="athlete", name="Again")
            except vocabulary.VocabularyError:
                pass
            else:
                raise AssertionError("a project cannot name two dimensions the same")
            session.rollback()
    finally:
        tv.clean(owner_engine, world)


def test_a_tenant_wide_key_is_unique_across_the_tenant(owner_engine, access_fixture):  # noqa: F811
    world = _seed(owner_engine)
    try:
        with Session(owner_engine) as session:
            first = vocabulary.create_dimension(
                session,
                world.projects["p1"],
                kind="scope",
                key="region",
                name="Region",
                tenant_wide=True,
            )
            assert not first.qualified and first.tenant_key == "region"
            try:
                vocabulary.create_dimension(
                    session,
                    world.projects["p2"],
                    kind="scope",
                    key="region",
                    name="Region",
                    tenant_wide=True,
                )
            except vocabulary.VocabularyError:
                pass
            else:
                raise AssertionError("two tenant-wide dimensions cannot share a key")
            session.rollback()
            try:
                session.execute(
                    text(
                        "INSERT INTO access_dimensions(id, tenant_id, project_id, kind, key, "
                        "name, qualified) "
                        "VALUES (:i, :t, :p, 'scope', :k, 'x', false)"
                    ),
                    {
                        "i": uuid.uuid4(),
                        "t": world.tenant,
                        "p": world.projects["p1"],
                        "k": f"{world.projects['p2']}/x",
                    },
                )
            except (IntegrityError, DBAPIError):
                session.rollback()
            else:
                raise AssertionError("a tenant key cannot impersonate a project key")
    finally:
        tv.clean(owner_engine, world)
