"""A half-run migration resumes, waits out busy tables and downgrades real data."""

# ruff: noqa: F811
from __future__ import annotations

import threading
import time
import uuid

import pytest
from alembic import command
from sqlalchemy import text
from sqlmodel import Session

from backend.migrations import tenant_access_activation as activation
from backend.modules.permissions.data_access import vocabulary
from backend.tests.integration.access.test_tenant_vocabulary_unify import world  # noqa: F401 - fixture
from backend.tests.support import tenant_vocabulary as tv
from backend.tests.support.data_access import access_fixture as access_fixture  # noqa: F401
from backend.tests.support.historical_access import at_access_revision, migration_config


@at_access_revision("0828")
@pytest.mark.parametrize("failing", ["_guard_triggers", "_swap_foreign_keys"])
def test_a_half_run_activation_resumes_instead_of_repeating(
    failing,
    engine,
    owner_engine,
    access_fixture,
    monkeypatch,  # noqa: F811
):
    config = migration_config(owner_engine)
    real = getattr(activation, failing)
    calls = {"n": 0}

    def once(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("injected failure")
        return real(*args, **kwargs)

    monkeypatch.setattr(activation, failing, once)
    with pytest.raises(Exception, match="injected failure"):
        command.upgrade(config, "0829")
    with owner_engine.connect() as connection:
        # A failure either rolled everything back or left recorded progress behind.
        if connection.scalar(text(tv.UNIFY_FUNCTION)):
            assert connection.scalar(
                text("SELECT to_regclass('lodge_private.migration_0829_progress')")
            )
    command.upgrade(config, "0829")
    with owner_engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0829"
        assert connection.scalar(text(tv.UNIFY_FUNCTION))
        triggers = connection.scalar(
            text("SELECT count(*) FROM pg_trigger WHERE tgname = 'lodge_access_tuple_scope'")
        )
        assert triggers == len(activation.GUARDED_TABLES)
        assert not connection.scalar(
            text(
                "SELECT count(*) FROM pg_constraint WHERE contype = 'f' AND NOT convalidated "
                "AND confrelid = 'public.access_tuples'::regclass"
            )
        )


@at_access_revision("0828")
def test_a_half_run_downgrade_resumes_and_a_plain_tenant_wide_dimension_does_not_block_it(
    engine,
    owner_engine,
    access_fixture,
    monkeypatch,  # noqa: F811
):
    world = tv.build_world(owner_engine, ("p1", "p2"))
    config = migration_config(owner_engine)
    command.upgrade(config, "0829")
    with Session(owner_engine) as session:
        vocabulary.create_dimension(
            session,
            world.projects["p1"],
            kind="scope",
            key="region",
            name="Region",
            tenant_wide=True,
        )
        session.commit()
    real = activation._restore_foreign_keys
    calls = {"n": 0}

    def once():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("injected failure")
        real()

    monkeypatch.setattr(activation, "_restore_foreign_keys", once)
    with pytest.raises(Exception, match="injected failure"):
        command.downgrade(config, "0828")
    command.downgrade(config, "0828")
    with owner_engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0828"
        assert not connection.scalar(text(tv.UNIFY_FUNCTION))
        assert (
            connection.scalar(text("SELECT key FROM access_dimensions WHERE key = 'region'"))
            == "region"
        )
    tv.clean(owner_engine, world)


@at_access_revision("0827")
def test_a_name_collision_stops_the_prepare_migration_loudly(
    engine,
    owner_engine,
    access_fixture,  # noqa: F811
):
    world = tv.build_world(owner_engine, ("p1",))
    project = world.projects["p1"]
    with Session(owner_engine) as session:
        for key in ("pii", f"{project}/pii"):
            session.execute(
                text(
                    "INSERT INTO access_dimensions(id, tenant_id, project_id, kind, key, name) "
                    "VALUES (:i, :t, :p, 'scope', :k, :k)"
                ),
                {"i": uuid.uuid4(), "t": world.tenant, "p": project, "k": key},
            )
        session.commit()
    with pytest.raises(Exception, match="differ only by a project prefix"):
        command.upgrade(migration_config(owner_engine), "0828")
    with owner_engine.connect() as connection:
        assert not connection.scalar(text("SELECT to_regclass('public.access_dimension_names')"))


def test_the_added_function_lists_match_the_sql(owner_engine, world):
    """``_ADDED`` and ``_REPLACED`` are what the downgrade drops and restores."""
    import re

    def names(pattern: str, *paths) -> set[str]:
        found = set()
        for path in paths:
            for schema, name in re.findall(pattern, path.read_text(), flags=re.MULTILINE):
                found.add(f"{schema}.{name}")
        return found

    # Objects and unify files are rerunnable, so they create with OR REPLACE.
    created = names(
        r"^CREATE (?:OR REPLACE )?FUNCTION (\w+)\.(\w+)\(",
        activation._OBJECTS_SQL,
        *activation._UNIFY_SQL,
    ) | names(r"^CREATE FUNCTION (\w+)\.(\w+)\(", activation._GUARDS_SQL)
    replaced = names(r"^CREATE OR REPLACE FUNCTION (\w+)\.(\w+)\(", activation._GUARDS_SQL)
    assert created == {signature.split("(")[0] for signature in activation._ADDED}
    assert replaced == {signature.split("(")[0] for signature in activation._REPLACED}
    with owner_engine.connect() as connection:
        for signature in (*activation._ADDED, *activation._REPLACED):
            assert connection.scalar(text("SELECT to_regprocedure(:s)"), {"s": signature}), (
                signature
            )


@at_access_revision("0828")
def test_downgrade_strips_keys_that_projects_of_one_tenant_share(
    engine,
    owner_engine,
    access_fixture,  # noqa: F811
):
    """Production has projects of one tenant with the same local key."""
    world = tv.build_world(owner_engine, ("p1", "p2", "p3"))
    with Session(owner_engine) as session:
        for project in ("p1", "p2", "p3"):
            tv.add_dimension(session, world, project, "legacy_marking", "marking", {"a": False})
        session.commit()
    config = migration_config(owner_engine)
    command.upgrade(config, "0829")
    command.downgrade(config, "0828")
    with owner_engine.connect() as connection:
        keys = connection.scalars(
            text("SELECT key FROM access_dimensions WHERE tenant_id = :t"), {"t": world.tenant}
        ).all()
    assert keys == ["legacy_marking"] * 3
    command.upgrade(config, "0829")
    tv.clean(owner_engine, world)


@at_access_revision("0828")
def test_a_project_cannot_hold_two_dimensions_that_downgrading_would_collide(
    engine,
    owner_engine,
    access_fixture,  # noqa: F811
):
    """The name bindings keep a project's local keys unique, so the downgrade check never trips."""
    world = tv.build_world(owner_engine, ("p1",))
    with Session(owner_engine) as session:
        tv.add_dimension(session, world, "p1", "region", "scope", {"x": False})
        session.commit()
    command.upgrade(migration_config(owner_engine), "0829")
    with Session(owner_engine) as session, pytest.raises(vocabulary.VocabularyError):
        vocabulary.create_dimension(
            session, world.projects["p1"], kind="scope", key="region", name="R", tenant_wide=True
        )
    command.downgrade(migration_config(owner_engine), "0828")
    tv.clean(owner_engine, world)


def _hold_a_write_lock(owner_engine, seconds: float) -> threading.Thread:
    """A writer that keeps ROW EXCLUSIVE on the vocabulary tables, as a long job would."""
    held = threading.Event()

    def run() -> None:
        with owner_engine.connect() as connection:
            for table in ("access_dimensions", "projects"):
                connection.execute(text(f"LOCK TABLE {table} IN ROW EXCLUSIVE MODE"))
            held.set()
            time.sleep(seconds)
            connection.rollback()

    thread = threading.Thread(target=run)
    thread.start()
    assert held.wait(10)
    return thread


@at_access_revision("0827")
def test_the_prepare_migration_waits_out_a_writer_holding_its_tables(
    engine,
    owner_engine,
    access_fixture,  # noqa: F811
):
    config = migration_config(owner_engine)
    thread = _hold_a_write_lock(owner_engine, 2.0)
    try:
        command.upgrade(config, "0828")
    finally:
        thread.join()
    with owner_engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0828"


@at_access_revision("0828")
def test_the_activation_migration_waits_out_a_writer_holding_its_tables(
    engine,
    owner_engine,
    access_fixture,  # noqa: F811
):
    config = migration_config(owner_engine)
    thread = _hold_a_write_lock(owner_engine, 2.0)
    try:
        command.upgrade(config, "0829")
        command.downgrade(config, "0828")
    finally:
        thread.join()
    with owner_engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0828"


def _once(monkeypatch, target: str, *, after: int = 0, then=None):
    """Make ``activation.<target>`` raise on its ``after + 1``-th call only."""
    real = getattr(activation, target)
    calls = {"n": 0}

    def wrapper(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == after + 1:
            raise RuntimeError("injected failure")
        return real(*args, **kwargs)

    monkeypatch.setattr(activation, target, wrapper)


@at_access_revision("0828")
def test_a_rerun_after_the_reference_swap_committed_finishes(
    engine,
    owner_engine,
    access_fixture,  # noqa: F811
    monkeypatch,
):
    config = migration_config(owner_engine)
    real = activation.steps

    def failing_after_swap(*statements):
        real(*statements)
        if any("RENAME CONSTRAINT" in statement for statement in statements):
            monkeypatch.setattr(activation, "steps", real)
            raise RuntimeError("injected failure")

    monkeypatch.setattr(activation, "steps", failing_after_swap)
    with pytest.raises(Exception, match="injected failure"):
        command.upgrade(config, "0829")
    command.upgrade(config, "0829")
    with owner_engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0829"
        assert not connection.scalar(
            text(
                "SELECT count(*) FROM pg_constraint "
                "WHERE confrelid = 'public.access_tuples'::regclass "
                "AND pg_get_constraintdef(oid) LIKE '%access_tuples(id, project_id)%'"
            )
        )


@at_access_revision("0828")
def test_a_rerun_keeps_the_references_it_already_validated(
    engine,
    owner_engine,
    access_fixture,  # noqa: F811
    monkeypatch,
):
    config = migration_config(owner_engine)
    _once(monkeypatch, "_validate", after=1)
    with pytest.raises(Exception, match="injected failure"):
        command.upgrade(config, "0829")
    query = text(
        "SELECT oid FROM pg_constraint WHERE conname LIKE '%\\_t' AND convalidated "
        "AND confrelid = 'public.access_tuples'::regclass"
    )
    with owner_engine.connect() as connection:
        kept = set(connection.scalars(query))
    assert kept
    command.upgrade(config, "0829")
    with owner_engine.connect() as connection:
        survivors = set(
            connection.scalars(
                text(
                    "SELECT oid FROM pg_constraint WHERE convalidated "
                    "AND confrelid = 'public.access_tuples'::regclass"
                )
            )
        )
    assert kept <= survivors


@at_access_revision("0828")
def test_validating_waits_out_a_writer_that_blocks_it(
    engine,
    owner_engine,
    access_fixture,  # noqa: F811
):
    held = threading.Event()

    def hold() -> None:
        with owner_engine.connect() as connection:
            connection.execute(
                text("LOCK TABLE access_requirement_contributions IN SHARE ROW EXCLUSIVE MODE")
            )
            held.set()
            time.sleep(2.0)
            connection.rollback()

    thread = threading.Thread(target=hold)
    thread.start()
    assert held.wait(10)
    try:
        command.upgrade(migration_config(owner_engine), "0829")
    finally:
        thread.join()
    with owner_engine.connect() as connection:
        assert connection.scalar(text("SELECT version_num FROM alembic_version")) == "0829"
        assert not connection.scalar(
            text(
                "SELECT count(*) FROM pg_constraint WHERE NOT convalidated AND conname LIKE '%\\_t'"
            )
        )


@at_access_revision("0828")
def test_a_failed_downgrade_keeps_the_guards_until_the_references_are_back(
    engine,
    owner_engine,
    access_fixture,  # noqa: F811
    monkeypatch,
):
    config = migration_config(owner_engine)
    command.upgrade(config, "0829")
    _once(monkeypatch, "_validate")
    with pytest.raises(Exception, match="injected failure"):
        command.downgrade(config, "0828")
    with owner_engine.connect() as connection:
        guards = connection.scalar(
            text("SELECT count(*) FROM pg_trigger WHERE tgname = 'lodge_access_tuple_scope'")
        )
    assert guards == len(activation.GUARDED_TABLES)
    command.downgrade(config, "0828")
    with owner_engine.connect() as connection:
        assert not connection.scalar(
            text("SELECT count(*) FROM pg_trigger WHERE tgname = 'lodge_access_tuple_scope'")
        )
