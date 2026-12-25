"""Runtime connections cannot recover owner privileges through role switching."""

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlmodel import create_engine

from backend.core.db.role_validation import ROLE_STATE_SQL, check_connection_role
from backend.core.security.sql_safety import quote_ident
from backend.tests.support.test_database import RUNTIME_ROLE


def test_owner_login_cannot_masquerade_as_a_runtime_connection(database_url, owner_engine):
    engine = create_engine(database_url, connect_args={"options": f"-c role={RUNTIME_ROLE}"})
    try:
        raw = engine.raw_connection()
        try:
            with pytest.raises(RuntimeError, match="runtime database role must be a non-owner"):
                check_connection_role(raw, system=False)
        finally:
            raw.close()
    finally:
        engine.dispose()


@pytest.mark.parametrize("schema", ["public", "lodge_private"])
@pytest.mark.parametrize("inherit", [False, True])
def test_owner_membership_is_rejected_without_granting_system_access(
    owner_engine, runtime_database_url, schema, inherit
):
    runtime = make_url(runtime_database_url).username
    assert runtime is not None
    owner = "lodge_owner_test_" + uuid.uuid4().hex
    table = "role_guard_" + uuid.uuid4().hex
    quoted_owner, quoted_runtime, quoted_schema = map(quote_ident, (owner, runtime, schema))
    quoted_table = f"{quoted_schema}.{quote_ident(table)}"
    engine = None
    try:
        with owner_engine.begin() as connection:
            connection.execute(text(f"CREATE ROLE {quoted_owner} NOLOGIN"))
            connection.execute(text(f"GRANT USAGE ON SCHEMA {quoted_schema} TO {quoted_owner}"))
            if schema == "lodge_private":
                connection.execute(
                    text(f"GRANT USAGE ON SCHEMA {quoted_schema} TO {quoted_runtime}")
                )
            connection.execute(
                text(f"ALTER ROLE {quoted_runtime} {'INHERIT' if inherit else 'NOINHERIT'}")
            )
            connection.execute(text(f"GRANT {quoted_owner} TO {quoted_runtime}"))
            connection.execute(text(f"CREATE TABLE {quoted_table}(id int, access_tuple_id uuid)"))
            connection.execute(text(f"INSERT INTO {quoted_table} VALUES(1, NULL)"))
            connection.execute(text(f"ALTER TABLE {quoted_table} ENABLE ROW LEVEL SECURITY"))
            connection.execute(text(f"CREATE POLICY deny ON {quoted_table} USING(false)"))
            connection.execute(text(f"ALTER TABLE {quoted_table} OWNER TO {quoted_owner}"))
            connection.execute(text(f"GRANT SELECT ON {quoted_table} TO {quoted_runtime}"))
        engine = create_engine(runtime_database_url)
        raw = engine.raw_connection()
        try:
            with raw.cursor() as cursor:
                cursor.execute(ROLE_STATE_SQL)
                state = cursor.fetchone()
                assert state[2] is inherit
                assert state[4] is True
                cursor.execute(f"SELECT count(*) FROM {quoted_table}")
                assert cursor.fetchone() == (1 if inherit else 0,)
            with pytest.raises(RuntimeError, match="runtime database role must be a non-owner"):
                check_connection_role(raw, system=False)
            with pytest.raises(RuntimeError, match="cannot bypass governed table policies"):
                check_connection_role(raw, system=True)
            with raw.cursor() as cursor:
                cursor.execute(f"SET ROLE {quoted_owner}")
                cursor.execute(f"SELECT count(*) FROM {quoted_table}")
                assert cursor.fetchone() == (1,)
        finally:
            raw.rollback()
            raw.close()
    finally:
        if engine is not None:
            engine.dispose()
        with owner_engine.begin() as connection:
            connection.execute(text(f"DROP TABLE IF EXISTS {quoted_table}"))
            connection.execute(text(f"REVOKE USAGE ON SCHEMA {quoted_schema} FROM {quoted_owner}"))
            connection.execute(text(f"DROP ROLE IF EXISTS {quoted_owner}"))
            connection.execute(text(f"ALTER ROLE {quoted_runtime} INHERIT"))
            if schema == "lodge_private":
                connection.execute(
                    text(f"REVOKE USAGE ON SCHEMA {quoted_schema} FROM {quoted_runtime}")
                )


def test_app_factory_rejects_an_owner_login_even_with_a_runtime_role(
    monkeypatch, owner_engine, database_url
):
    from backend import app_database
    from backend.config import settings

    url = make_url(database_url).update_query_dict({"options": f"-c role={RUNTIME_ROLE}"})
    monkeypatch.setattr(
        app_database, "sync_database_url", url.render_as_string(hide_password=False)
    )
    monkeypatch.setattr(settings, "debug", False)
    engine = app_database._engine(1, 0, 5)
    try:
        with pytest.raises(RuntimeError, match="runtime database role must be a non-owner"):
            with engine.connect():
                pytest.fail("owner login acquired a runtime app connection")
    finally:
        engine.dispose()


def test_app_factory_accepts_an_actual_nonowner_login(monkeypatch, runtime_database_url):
    from backend import app_database
    from backend.config import settings

    monkeypatch.setattr(app_database, "sync_database_url", runtime_database_url)
    monkeypatch.setattr(settings, "debug", False)
    engine = app_database._engine(1, 0, 5)
    try:
        with engine.connect() as connection:
            assert (
                connection.scalar(text("SELECT current_user"))
                == make_url(runtime_database_url).username
            )
    finally:
        engine.dispose()


def test_repeated_runtime_role_provision_does_not_rewrite_cluster_role(owner_engine):
    from backend.core.db.app_role import provision_app_role

    def state():
        with owner_engine.connect() as connection:
            return connection.execute(
                text(
                    "SELECT xmin::text,rolsuper,rolcreatedb,rolcreaterole,"
                    "rolreplication,rolbypassrls "
                    "FROM pg_authid WHERE rolname=:name"
                ),
                {"name": RUNTIME_ROLE},
            ).one()

    before = state()
    assert not any(before[1:])
    provision_app_role(owner_engine, RUNTIME_ROLE)
    assert state() == before
