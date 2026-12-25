"""The tenant vocabulary's privileged surface, guards and recovery paths hold under attack.

Every test here is a finding from the independent review of the vocabulary: what
the runtime role can reach, what a direct write may attach, how a half-run
migration recovers, and what combining dimensions refuses.
"""

# ruff: noqa: F811
from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session

from backend.core.middleware.principal_context import principal_scope
from backend.migrations import tenant_access_activation as activation
from backend.migrations import tenant_access_vocabulary as preparation
from backend.modules.permissions.data_access import unify, vocabulary
from backend.modules.permissions.data_access.authority import AuthorityRequired
from backend.tests.integration.access.test_tenant_vocabulary_unify import (
    _administrator,
    _unify,
    world,  # noqa: F401 - fixture
)
from backend.tests.support import tenant_vocabulary as tv
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401

# What the runtime role may still run: tenant-checked readers and invoker guards.
_RUNTIME_MAY_CALL = {
    "public.lodge_access_scope(uuid)",
    "public.lodge_access_dimension_id(uuid,text)",
    "public.lodge_access_dimension_in_project(uuid,uuid)",
    "public.lodge_access_key_in_project(uuid,uuid)",
    "public.lodge_access_tenant_visible(uuid)",
    "public.lodge_access_in_scope(uuid,uuid,uuid)",
    "public.lodge_access_project_governs(uuid,uuid,uuid)",
    "public.lodge_access_note_tuple_use(uuid,uuid)",
    "public.lodge_access_project_shares_vocabulary(uuid)",
    "public.lodge_access_vocabulary_rewrite()",
    "public.lodge_access_lock_scope(uuid)",
    "public.lodge_access_qualify(uuid,text)",
    "public.lodge_access_local_key(text)",
    "public.lodge_access_dimension_qualify()",
    "public.lodge_access_dimension_bind()",
    "public.lodge_access_tuple_scope_guard()",
    "public.lodge_unify_access_dimensions(uuid,uuid[],text,text)",
}


def _runtime_session(engine, tenant: uuid.UUID, person=None) -> Session:
    session = Session(engine)
    tv.act_as(session, tenant, person)
    return session


def test_the_runtime_role_cannot_reach_the_rewrite_machinery(engine, owner_engine, world):
    added = (*activation._ADDED, *preparation._ADDED)
    with owner_engine.connect() as connection:
        assert not connection.scalar(
            text("SELECT has_schema_privilege('lodge_app', 'lodge_private', 'USAGE')")
        )
        reachable = {
            signature
            for signature in added
            if connection.scalar(
                text("SELECT has_function_privilege('lodge_app', to_regprocedure(:s), 'EXECUTE')"),
                {"s": signature},
            )
            and not signature.startswith("lodge_private.")
        }
    assert reachable <= _RUNTIME_MAY_CALL, reachable - _RUNTIME_MAY_CALL
    for signature in ("begin_access_rewrite()", "end_access_rewrite()", "note_shared_tuples(uuid)"):
        with Session(engine) as session, pytest.raises(DBAPIError, match="permission denied"):
            arguments = "NULL" if "uuid" in signature else ""
            session.execute(text(f"SELECT lodge_private.{signature.split('(')[0]}({arguments})"))


def test_the_runtime_role_cannot_start_a_rewrite_or_answer_for_another_tenant(
    engine, owner_engine, world
):
    other = tv.build_world(owner_engine, ("q1",))
    try:
        with Session(owner_engine) as session:
            tv.add_dimension(session, other, "q1", "team", "scope", {"red": False})
            session.commit()
        foreign = other.projects["q1"]
        with _runtime_session(engine, world.tenant) as session:
            assert session.scalar(text("SELECT lodge_access_scope(:p)"), {"p": foreign}) is None
            assert (
                session.scalar(text("SELECT lodge_access_dimension_id(:p, 'team')"), {"p": foreign})
                is None
            )
            assert not session.scalar(
                text("SELECT lodge_access_dimension_in_project(:d, :p)"),
                {"d": other.dimensions["q1.team"], "p": foreign},
            )
            assert not session.scalar(
                text("SELECT lodge_access_key_in_project(:k, :p)"),
                {"k": other.keys["q1.team.red"], "p": foreign},
            )
            assert session.scalar(
                text("SELECT lodge_access_scope(:p)"), {"p": world.projects["p1"]}
            ) == (world.tenant)
            with pytest.raises(DBAPIError, match="outside the caller organization"):
                session.execute(text("SELECT lodge_access_lock_scope(:s)"), {"s": other.tenant})
            session.rollback()
            # The rewrite flag is only true for a transaction that holds a minted token.
            session.execute(
                text("SELECT set_config('lodge.access_vocabulary_rewrite', :v, true)"),
                {"v": str(uuid.uuid4())},
            )
            assert not session.scalar(text("SELECT lodge_access_vocabulary_rewrite()"))
    finally:
        tv.clean(owner_engine, other)


def test_a_direct_write_cannot_attach_another_tenants_tuple(owner_engine, world):
    other = tv.build_world(owner_engine, ("q1",))
    try:
        with Session(owner_engine) as session:
            tv.add_dimension(session, other, "q1", "team", "scope", {"red": False})
            tv.require(session, other, "q1", "q1-red", scope=("team", "red"))
            session.commit()
        insert = (
            "INSERT INTO access_requirement_contributions(tenant_id, project_id, target_kind, "
            "target_id, source_kind, source_id, tuple_id) "
            "VALUES (:tenant, :project, 'document', :target, 'direct', :source, :tuple)"
        )
        with Session(owner_engine) as session:
            params = {
                "tenant": world.tenant,
                "project": world.projects["p1"],
                "target": uuid.uuid4(),
                "source": uuid.uuid4(),
            }
            with pytest.raises(DBAPIError, match="belongs to another organization"):
                session.execute(text(insert), {**params, "tuple": other.tuples["q1-red"]})
            session.rollback()
            # A tuple of another project of the same tenant is accepted.
            session.execute(text(insert), {**params, "tuple": world.tuples["p2-blue"]})
            session.rollback()
    finally:
        tv.clean(owner_engine, other)


def test_a_grant_needs_a_key_the_project_has_a_name_for(owner_engine, world):
    insert = (
        "INSERT INTO access_principal_grants(tenant_id, project_id, principal_kind, "
        "principal_id, key_id, source_kind, source_id) "
        "VALUES (:t, :p, 'user', :u, :k, 'direct', :s)"
    )
    params = {
        "t": world.tenant,
        "u": world.people["bob"].principal_id,
        "s": uuid.uuid4(),
    }
    with Session(owner_engine) as session:
        # P3 has no name for P1's dimension, even though both belong to one tenant.
        with pytest.raises(DBAPIError, match="grant key must belong to the project"):
            session.execute(
                text(insert),
                {**params, "p": world.projects["p3"], "k": world.keys["p1.pii.restricted"]},
            )
        session.rollback()
        session.execute(
            text(insert),
            {**params, "p": world.projects["p1"], "k": world.keys["p1.pii.restricted"]},
        )
        session.rollback()


def _unbound_authority(owner_engine, world, project: str, dimension: str) -> None:
    """``project`` holds dimension-wide authority over a dimension it has no name for."""
    with Session(owner_engine) as session:
        session.execute(
            text(
                "INSERT INTO access_dimension_names(tenant_id, project_id, name, dimension_id) "
                "VALUES (:t, :p, 'borrowed', :d)"
            ),
            {"t": world.tenant, "p": world.projects[project], "d": world.dimensions[dimension]},
        )
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id, project_id, dimension_id, "
                "holder_kind, holder_id, may_grant, may_assign, may_remove) "
                "VALUES (:t, :p, :d, 'user', :h, true, true, true)"
            ),
            {
                "t": world.tenant,
                "p": world.projects[project],
                "d": world.dimensions[dimension],
                "h": uuid.UUID(world.people["bob"].principal_id),
            },
        )
        session.execute(
            text("DELETE FROM access_dimension_names WHERE project_id=:p AND name='borrowed'"),
            {"p": world.projects[project]},
        )
        session.commit()


def test_unifying_refuses_while_an_unbound_project_holds_authority(owner_engine, world):
    actor = _administrator(world, owner_engine)
    _unbound_authority(owner_engine, world, "p3", "p1.pii")
    with pytest.raises(vocabulary.VocabularyInUse, match="still holds authority"):
        _unify(owner_engine, world, actor)
    with Session(owner_engine) as session:
        assert session.scalar(
            text("SELECT count(*) FROM access_dimensions WHERE id=:i"),
            {"i": world.dimensions["p2.pii"]},
        )


def test_unifying_needs_authority_in_a_bound_project_that_holds_authority(owner_engine, world):
    actor = _administrator(world, owner_engine)
    with Session(owner_engine) as session:
        session.execute(
            text(
                "INSERT INTO access_dimension_names(tenant_id, project_id, name, dimension_id) "
                "VALUES (:t, :p, 'borrowed', :d)"
            ),
            {"t": world.tenant, "p": world.projects["p3"], "d": world.dimensions["p1.pii"]},
        )
        session.execute(
            text(
                "INSERT INTO access_key_authorities(tenant_id, project_id, dimension_id, "
                "holder_kind, holder_id, may_grant, may_assign, may_remove) "
                "VALUES (:t, :p, :d, 'user', :h, true, true, true)"
            ),
            {
                "t": world.tenant,
                "p": world.projects["p3"],
                "d": world.dimensions["p1.pii"],
                "h": uuid.UUID(world.people["bob"].principal_id),
            },
        )
        session.commit()
    with pytest.raises((AuthorityRequired, PermissionError)):
        _unify(owner_engine, world, actor)


def test_unifying_refuses_rows_administered_by_a_project_outside_the_combine(owner_engine, world):
    actor = _administrator(world, owner_engine)
    # P3 keeps a grant of a key the combine replaces although it has no name for the dimension.
    with Session(owner_engine) as session:
        session.execute(
            text(
                "INSERT INTO access_dimension_names(tenant_id, project_id, name, dimension_id) "
                "VALUES (:t, :p, 'borrowed', :d)"
            ),
            {"t": world.tenant, "p": world.projects["p3"], "d": world.dimensions["p2.pii"]},
        )
        session.execute(
            text(
                "INSERT INTO access_principal_grants(tenant_id, project_id, principal_kind, "
                "principal_id, key_id, source_kind, source_id) "
                "VALUES (:t, :p, 'user', :u, :k, 'direct', :s)"
            ),
            {
                "t": world.tenant,
                "p": world.projects["p3"],
                "u": world.people["bob"].principal_id,
                "k": world.keys["p2.pii.restricted"],
                "s": uuid.uuid4(),
            },
        )
        session.execute(
            text("DELETE FROM access_dimension_names WHERE project_id=:p AND name='borrowed'"),
            {"p": world.projects["p3"]},
        )
        session.commit()
    with pytest.raises(vocabulary.VocabularyInUse):
        _unify(owner_engine, world, actor, survivor="p1", others=("p2",))
    with Session(owner_engine) as session:
        assert session.scalar(
            text("SELECT count(*) FROM access_dimensions WHERE id=:i"),
            {"i": world.dimensions["p2.pii"]},
        )


def test_unifying_registers_its_receipts_before_reading_as_the_runtime_role(
    engine, owner_engine, world
):
    actor = _administrator(world, owner_engine)
    person = world.people["alice"]
    with _runtime_session(engine, world.tenant, person) as session, principal_scope(person):
        result = unify.unify_dimensions(
            session,
            actor,
            tenant_id=world.tenant,
            survivor_id=world.dimensions["p1.pii"],
            merged_ids=[world.dimensions["p2.pii"]],
            key="pii",
            name="Combined",
        )
        session.commit()
    assert result["counts"]["keys_merged"] == 1


def test_a_refused_combine_names_the_project_and_what_is_missing(owner_engine, world):
    actor = _administrator(world, owner_engine, projects=("p1",))
    with pytest.raises(AuthorityRequired) as refused:
        _unify(owner_engine, world, actor)
    message = str(refused.value)
    assert "Vocabulary p2" in message
    assert "authority to" in message and "labels" in message


def test_unify_failures_say_what_failed():
    def failure(code: str, constraint: str | None = None) -> DBAPIError:
        diag = SimpleNamespace(constraint_name=constraint, message_primary="boom")
        return DBAPIError("statement", {}, SimpleNamespace(pgcode=code, diag=diag))

    key = unify._translate(failure("23505", "access_dimensions_tenant_id_key_key"))
    assert isinstance(key, vocabulary.VocabularyError)
    assert "tenant key already exists" in str(key)
    other = unify._translate(failure("23505", "access_keys_dimension_id_value_key"))
    assert isinstance(other, vocabulary.VocabularyInUse)
    assert "tenant key" not in str(other)


def test_a_project_that_only_uses_a_shared_dimension_cannot_rename_or_delete_it(
    owner_engine, world
):
    actor = _administrator(world, owner_engine)
    _unify(owner_engine, world, actor)
    with Session(owner_engine) as session:
        p1, p2, shared = world.projects["p1"], world.projects["p2"], world.dimensions["p1.pii"]
        with pytest.raises(vocabulary.VocabularyInUse, match="shared by 2 projects"):
            vocabulary.rename_dimension(session, p2, shared, name="Hijacked")
        with pytest.raises(vocabulary.VocabularyInUse, match="shared by 2 projects"):
            vocabulary.delete_dimension(session, p2, shared)
        assert vocabulary.rename_dimension(session, p1, shared, name="Owned").name == "Owned"
        names = session.scalar(
            text("SELECT count(*) FROM access_dimension_names WHERE dimension_id=:d"),
            {"d": shared},
        )
        assert names >= 2
        session.rollback()


def test_the_list_agrees_with_what_the_sql_resolves(owner_engine, world):
    actor = _administrator(world, owner_engine)
    _unify(owner_engine, world, actor)
    with Session(owner_engine) as session:
        for project in ("p1", "p2", "p3"):
            listed = {d.id for d in vocabulary.list_dimensions(session, world.projects[project])}
            resolved = {
                identifier
                for (identifier,) in session.execute(
                    text(
                        "SELECT d.id FROM access_dimensions d WHERE "
                        "lodge_access_dimension_in_project(d.id, :p) "
                        "AND NOT lodge_access_dimension_is_system(d.key)"
                    ),
                    {"p": world.projects[project]},
                )
            }
            assert listed == resolved
