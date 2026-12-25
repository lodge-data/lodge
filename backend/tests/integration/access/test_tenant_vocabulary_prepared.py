"""During a rolling release the new code runs on the prepared (0828) schema.

Revision 0828 only adds what the previous release cannot notice. These tests
stop the schema there. The first set drives the new code's core paths against
it, with keys still stored as written. The second shows SQL written for the
previous release still inserts and reads a plain key.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from backend.modules.permissions.data_access import dimension_names, unify, vocabulary
from backend.modules.permissions.data_access.authority import Actor
from backend.tests.support import tenant_vocabulary as tv
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401
from backend.tests.support.historical_access import at_access_revision
from backend.tests.support.tenant_vocabulary import PEOPLE


def _seed(owner_engine) -> tv.World:
    world = tv.build_world(owner_engine)
    with Session(owner_engine) as session:
        tv.add_dimension(
            session, world, "p1", "athlete", "scope", {"first": False, "second": False}
        )
        tv.add_dimension(session, world, "p1", "pii", "marking", {"restricted": True})
        tv.add_dimension(session, world, "p2", "athlete", "scope", {"x": False})
        tv.add_dimension(session, world, "p2", "pii", "marking", {"restricted": False})
        tv.require(session, world, "p1", "p1-first", scope=("athlete", "first"))
        tv.require(
            session, world, "p1", "p1-secret", scope=("athlete", "first"), marking="pii.restricted"
        )
        tv.require(session, world, "p2", "p2-x", scope=("athlete", "x"))
        tv.require(session, world, "p2", "p2-pii", marking="pii.restricted")
        tv.grant(session, world, "alice", "p1", keys=("athlete.first", "pii.restricted"))
        tv.grant(session, world, "bob", "p2", keys=("pii.restricted",))
        tv.grant(session, world, "carol", "p2", keys=("athlete.x",))
        session.commit()
    return world


@at_access_revision("0828")
def test_new_code_resolves_creates_and_refreshes_before_activation(
    engine,
    owner_engine,
    access_fixture,  # noqa: F811
):
    world = _seed(owner_engine)
    try:
        with Session(owner_engine) as session:
            p1, p2 = world.projects["p1"], world.projects["p2"]
            # The bindings hold the plain form: nothing is qualified yet.
            stored = session.scalar(
                text("SELECT key FROM access_dimensions WHERE id=:i"),
                {"i": world.dimensions["p1.pii"]},
            )
            assert stored == "pii"
            assert (
                dimension_names.resolve_dimension(session, p2, "pii") == world.dimensions["p2.pii"]
            )
            assert (
                dimension_names.resolve_key(session, p1, "pii", "restricted")
                == world.keys["p1.pii.restricted"]
            )
            listed = {item.key: item for item in vocabulary.list_dimensions(session, p1)}
            assert set(listed) == {"athlete", "pii"} and listed["pii"].project_count == 1
            # Creating a dimension and a key binds the name and works on the old functions.
            created = vocabulary.create_dimension(
                session, p1, kind="scope", key="team", name="Team"
            )
            assert dimension_names.resolve_dimension(session, p1, "team") == created.id
            key = vocabulary.create_key(session, p1, created.id, value="red")
            assert key.value == "red"
            with pytest.raises(vocabulary.VocabularyError):
                vocabulary.create_dimension(session, p1, kind="scope", key="team", name="Again")
            session.rollback()
            # Tenant-wide dimensions and unification wait for activation.
            with pytest.raises(vocabulary.VocabularyInUse):
                vocabulary.create_dimension(
                    session, p1, kind="scope", key="region", name="Region", tenant_wide=True
                )
            with pytest.raises(vocabulary.VocabularyInUse):
                unify.unify_dimensions(
                    session,
                    Actor(uuid.uuid4(), administrator=True),
                    tenant_id=world.tenant,
                    survivor_id=world.dimensions["p1.pii"],
                    merged_ids=[world.dimensions["p2.pii"]],
                    key="pii",
                    name="Combined",
                )
            session.rollback()
        # Grants and tuple creation refresh visibility exactly as the definition says.
        assert tv.everyone_sees(owner_engine, world) == {
            p: tv.modelled_documents(owner_engine, world, p) for p in PEOPLE
        }
        assert "p2-pii" in tv.visible_documents(owner_engine, world, "bob")
        assert "p2-pii" not in tv.visible_documents(owner_engine, world, "alice")
    finally:
        tv.clean(owner_engine, world)


@at_access_revision("0828")
def test_sql_written_for_the_previous_release_still_works(
    engine,
    owner_engine,
    access_fixture,  # noqa: F811
):
    world = _seed(owner_engine)
    project = world.projects["p3"]
    try:
        with Session(owner_engine) as session:
            identifier = uuid.uuid4()
            # The previous release inserts a plain key, conflicting per project.
            insert = (
                "INSERT INTO access_dimensions(id, tenant_id, project_id, kind, key, name) "
                "VALUES (:i, :t, :p, 'marking', 'operator_markings', 'Markings') "
                "ON CONFLICT (project_id, key) DO NOTHING"
            )
            for _ in range(2):
                session.execute(text(insert), {"i": identifier, "t": world.tenant, "p": project})
            # It reads the key back by the plain name, and the binding follows the insert.
            assert (
                session.scalar(
                    text(
                        "SELECT id FROM access_dimensions "
                        "WHERE project_id=:p AND key='operator_markings'"
                    ),
                    {"p": project},
                )
                == identifier
            )
            assert (
                dimension_names.resolve_dimension(session, project, "operator_markings")
                == identifier
            )
            session.execute(
                text(
                    "INSERT INTO access_key_authorities(tenant_id, project_id, dimension_id, "
                    "holder_kind, holder_id, may_grant) VALUES (:t, :p, :d, 'user', :u, true) "
                    "ON CONFLICT (dimension_id, key_id, holder_kind, holder_id) DO NOTHING"
                ),
                {"t": world.tenant, "p": project, "d": identifier, "u": world.owner},
            )
            # Two projects may still reuse a name, and the old uniqueness still holds per project.
            with pytest.raises(IntegrityError):
                session.execute(
                    text(
                        "INSERT INTO access_dimensions(id, tenant_id, project_id, kind, key, name) "
                        "VALUES (gen_random_uuid(), :t, :p, 'marking', "
                        "'operator_markings', 'Again')"
                    ),
                    {"t": world.tenant, "p": project},
                )
            session.rollback()
            session.execute(text(insert), {"i": identifier, "t": world.tenant, "p": project})
            session.execute(
                text("DELETE FROM access_key_authorities WHERE dimension_id=:d"), {"d": identifier}
            )
            session.execute(text("DELETE FROM access_dimensions WHERE id=:d"), {"d": identifier})
            assert dimension_names.resolve_dimension(session, project, "operator_markings") is None
            session.rollback()
    finally:
        tv.clean(owner_engine, world)
