"""Cross-project tuples combine inside a tenant, and unifying dimensions is exact and audited."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.modules.permissions.data_access import dimension_names, unify, vocabulary
from backend.modules.permissions.data_access.authority import Actor, AuthorityRequired
from backend.tests.support import tenant_vocabulary as tv
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401
from backend.tests.support.tenant_vocabulary import PEOPLE


@pytest.fixture
def world(owner_engine, access_fixture):  # noqa: F811
    built = tv.build_world(owner_engine, ("p1", "p2", "p3"))
    with Session(owner_engine) as session:
        tv.add_dimension(
            session, built, "p1", "pii", "marking", {"restricted": True, "general": False}
        )
        tv.add_dimension(
            session, built, "p2", "pii", "marking", {"restricted": False, "extra": False}
        )
        tv.add_dimension(session, built, "p1", "team", "scope", {"red": False})
        tv.add_dimension(session, built, "p2", "team", "scope", {"red": False, "blue": False})
        tv.require(session, built, "p1", "p1-restricted", marking="pii.restricted")
        tv.require(session, built, "p2", "p2-restricted", marking="pii.restricted")
        tv.require(session, built, "p2", "p2-extra", marking="pii.extra")
        tv.require(session, built, "p1", "p1-red", scope=("team", "red"))
        tv.require(session, built, "p2", "p2-blue", scope=("team", "blue"))
        tv.grant(session, built, "alice", "p1", keys=("pii.restricted",))
        tv.grant(session, built, "bob", "p2", keys=("pii.restricted",))
        tv.grant(session, built, "bob", "p2", keys=("team.blue",))
        tv.grant(session, built, "carol", "p1", keys=("team.red",))
        session.commit()
    yield built
    tv.clean(owner_engine, built)


def _administrator(world, owner_engine, *, projects=("p1", "p2")) -> Actor:
    """An administrator who also holds marking authority over each project's dimension."""
    holder = uuid.UUID(world.people["alice"].principal_id)
    with Session(owner_engine) as session:
        for project in projects:
            for name in ("pii", "team"):
                session.execute(
                    text(
                        "INSERT INTO access_key_authorities(tenant_id, project_id, dimension_id, "
                        "holder_kind, holder_id, may_grant, may_assign, may_remove) "
                        "VALUES (:t, :p, :d, 'user', :h, true, true, true)"
                    ),
                    {
                        "t": world.tenant,
                        "p": world.projects[project],
                        "d": world.dimensions[f"{project}.{name}"],
                        "h": holder,
                    },
                )
        session.commit()
    return Actor(holder, administrator=True)


def _unify(owner_engine, world, actor, names=("pii",), survivor="p1", others=("p2",), key="pii"):
    with Session(owner_engine) as session, principal_scope(world.people["alice"]):
        session.execute(text("SELECT set_config('lodge.principal_kind', 'user', true)"))
        session.execute(
            text("SELECT set_config('lodge.principal_id', :i, true)"),
            {"i": world.people["alice"].principal_id},
        )
        result = unify.unify_dimensions(
            session,
            actor,
            tenant_id=world.tenant,
            survivor_id=world.dimensions[f"{survivor}.{names[0]}"],
            merged_ids=[world.dimensions[f"{o}.{names[0]}"] for o in others],
            key=key,
            name="Combined",
        )
        session.commit()
        return result


def test_tuples_of_two_projects_in_one_tenant_combine_and_validate(owner_engine, world):
    with Session(owner_engine) as session:
        combined = session.scalar(
            text("SELECT lodge_combine_access_tuples(:p, CAST(:t AS uuid[]))"),
            {
                "p": world.projects["p1"],
                "t": [str(world.tuples["p1-red"]), str(world.tuples["p2-blue"])],
            },
        )
        row = session.execute(
            text("SELECT scope_requirements, project_id FROM access_tuples WHERE id=:i"),
            {"i": combined},
        ).one()
        assert len(row[0]) == 2 and row[1] == world.projects["p1"]
        session.commit()


def test_tuples_of_two_tenants_still_refuse_to_combine(owner_engine, world):
    other = tv.build_world(owner_engine, ("q1",))
    try:
        with Session(owner_engine) as session:
            tv.add_dimension(session, other, "q1", "team", "scope", {"red": False})
            tv.require(session, other, "q1", "q1-red", scope=("team", "red"))
            session.commit()
            with pytest.raises(DBAPIError, match="invalid access requirement references"):
                session.execute(
                    text("SELECT lodge_combine_access_tuples(:p, CAST(:t AS uuid[]))"),
                    {
                        "p": world.projects["p1"],
                        "t": [str(world.tuples["p1-red"]), str(other.tuples["q1-red"])],
                    },
                )
            session.rollback()
            # A requirement may not name another tenant's dimension either.
            with pytest.raises(DBAPIError, match="invalid scope dimension"):
                session.execute(
                    text(
                        "INSERT INTO access_tuples(tenant_id, project_id, scope_requirements, "
                        "markings, fingerprint) VALUES (:t, :p, CAST(:s AS jsonb), '{}', 'x')"
                    ),
                    {
                        "t": world.tenant,
                        "p": world.projects["p1"],
                        "s": '[{"dimension_id": "%s", "acceptable_keys": ["%s"]}]'
                        % (other.dimensions["q1.team"], other.keys["q1.team.red"]),
                    },
                )
            session.rollback()
    finally:
        tv.clean(owner_engine, other)


def test_unifying_gives_each_person_the_union_and_nothing_else(owner_engine, engine, world):
    actor = _administrator(world, owner_engine)
    before = tv.everyone_sees(owner_engine, world)
    assert "p2-restricted" not in before["alice"] and "p1-restricted" not in before["bob"]
    result = _unify(owner_engine, world, actor)
    after = tv.everyone_sees(owner_engine, world)
    assert after == {p: tv.modelled_documents(owner_engine, world, p) for p in PEOPLE}
    # Each person gains exactly the records the other project's holders of the same key saw.
    assert after["alice"] == before["alice"] | {"p2-restricted"}
    assert after["bob"] == before["bob"] | {"p1-restricted"}
    assert "p2-extra" not in after["alice"] | after["bob"]
    assert after["carol"] == before["carol"]
    assert result["counts"]["keys_merged"] == 1
    with Session(owner_engine) as session:
        # The survivor is keyed for the whole tenant and both projects still resolve their name.
        stored = session.execute(
            text("SELECT key, qualified, name FROM access_dimensions WHERE id=:i"),
            {"i": world.dimensions["p1.pii"]},
        ).one()
        assert tuple(stored) == ("pii", False, "Combined")
        for project in ("p1", "p2"):
            assert (
                dimension_names.resolve_dimension(session, world.projects[project], "pii")
                == world.dimensions["p1.pii"]
            )
        assert (
            session.scalar(
                text("SELECT count(*) FROM access_dimensions WHERE id=:i"),
                {"i": world.dimensions["p2.pii"]},
            )
            == 0
        )
        # Project 2 can still list, extend and look up the combined dimension by its own name.
        listed = {
            item.key: item for item in vocabulary.list_dimensions(session, world.projects["p2"])
        }
        assert listed["pii"].id == world.dimensions["p1.pii"] and listed["pii"].project_count == 2
        added = vocabulary.create_key(
            session, world.projects["p2"], world.dimensions["p1.pii"], value="fresh"
        )
        assert added.value == "fresh"
        session.rollback()


def test_unifying_keeps_a_seal_and_the_other_projects_authority(owner_engine, world):
    actor = _administrator(world, owner_engine)
    _unify(owner_engine, world, actor)
    with Session(owner_engine) as session:
        merged = session.execute(
            text(
                "SELECT k.id, k.sealed, k.dimension_id FROM access_keys k "
                "WHERE k.dimension_id=:d AND k.value='restricted'"
            ),
            {"d": world.dimensions["p1.pii"]},
        ).one()
        # P1's restricted key was sealed and P2's was not: the merged key is sealed.
        assert merged.sealed and merged.id == world.keys["p1.pii.restricted"]
        with pytest.raises(DBAPIError, match="Sealed mode is fixed"):
            session.execute(
                text("UPDATE access_keys SET sealed=false WHERE id=:i"), {"i": merged.id}
            )
        session.rollback()
        projects = set(
            session.scalars(
                text("SELECT project_id FROM access_key_authorities WHERE dimension_id=:d"),
                {"d": world.dimensions["p1.pii"]},
            )
        )
        assert projects == {world.projects["p1"], world.projects["p2"]}


def test_unifying_is_refused_without_authority_over_every_project(owner_engine, world):
    actor = _administrator(world, owner_engine, projects=("p1",))
    with pytest.raises(AuthorityRequired):
        _unify(owner_engine, world, actor)
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text("SELECT count(*) FROM access_dimensions WHERE id=:i"),
                {"i": world.dimensions["p2.pii"]},
            )
            == 1
        )


def test_unifying_is_audited_and_refuses_different_kinds(owner_engine, world):
    actor = _administrator(world, owner_engine)
    with Session(owner_engine) as session, principal_scope(world.people["alice"]):
        session.execute(text("SELECT set_config('lodge.principal_kind', 'user', true)"))
        session.execute(
            text("SELECT set_config('lodge.principal_id', :i, true)"),
            {"i": world.people["alice"].principal_id},
        )
        with pytest.raises(vocabulary.VocabularyError, match="cannot be combined"):
            unify.unify_dimensions(
                session,
                actor,
                tenant_id=world.tenant,
                survivor_id=world.dimensions["p1.pii"],
                merged_ids=[world.dimensions["p2.team"]],
                key="mixed",
                name="Mixed",
            )
        session.rollback()
    result = _unify(owner_engine, world, actor)
    with Session(owner_engine) as session:
        record = session.execute(
            text(
                "SELECT survivor_id, merged_ids, tenant_key, actor_id, project_ids "
                "FROM lodge_private.access_vocabulary_unifications WHERE id=:i"
            ),
            {"i": uuid.UUID(str(result["id"]))},
        ).one()
        assert record.survivor_id == world.dimensions["p1.pii"]
        assert record.merged_ids == [world.dimensions["p2.pii"]]
        assert record.tenant_key == "pii"
        assert str(record.actor_id) == world.people["alice"].principal_id
        assert set(record.project_ids) == {world.projects["p1"], world.projects["p2"]}


def test_unifying_scope_dimensions_rewrites_grants_and_requirements(owner_engine, engine, world):
    actor = _administrator(world, owner_engine)
    before = tv.everyone_sees(owner_engine, world)
    _unify(owner_engine, world, actor, names=("team",), key="team")
    after = tv.everyone_sees(owner_engine, world)
    assert after == {p: tv.modelled_documents(owner_engine, world, p) for p in PEOPLE}
    # Same value "red" in both projects became one key: carol (red in p1) now also sees nothing new
    # in p2 because no p2 record requires red, but bob keeps blue.
    assert after["bob"] == before["bob"] and after["carol"] == before["carol"]
    with Session(owner_engine) as session:
        assert (
            session.scalar(
                text("SELECT count(*) FROM access_keys WHERE dimension_id=:d"),
                {"d": world.dimensions["p1.team"]},
            )
            == 2
        )
        leftover = session.scalar(
            text("SELECT count(*) FROM access_tuples WHERE scope_requirements::text LIKE :p"),
            {"p": f"%{world.dimensions['p2.team']}%"},
        )
        assert leftover == 0
