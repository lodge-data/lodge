"""Identity settings and the runtime role that row-level security depends on."""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, create_engine

from backend.core.db.app_role import provision_app_role
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.tests.support.test_database import RUNTIME_ROLE

_READ = text(
    "SELECT current_setting('lodge.tenant_id', true), "
    "current_setting('lodge.principal_kind', true), "
    "current_setting('lodge.principal_id', true)"
)


def _settings(session_or_connection) -> tuple[str, str, str]:
    row = session_or_connection.execute(_READ).one()
    return tuple(value or "" for value in row)  # type: ignore[return-value]


def test_settings_follow_the_ambient_tenant_and_principal(engine: Engine) -> None:
    tenant_id = uuid.uuid4()
    with tenant_scope(tenant_id), principal_scope(AccessPrincipal("user", "u-1")):
        with Session(engine) as session:
            assert _settings(session) == (str(tenant_id), "user", "u-1")
    with Session(engine) as session:
        assert _settings(session) == ("", "", "")


def test_a_scope_entered_mid_transaction_restamps_the_open_transaction(engine: Engine) -> None:
    first, second = uuid.uuid4(), uuid.uuid4()
    with Session(engine) as session:
        with tenant_scope(first):
            assert _settings(session)[0] == str(first)
            with tenant_scope(second):
                assert _settings(session)[0] == str(second)
            assert _settings(session)[0] == str(first)


def test_each_transaction_on_a_connection_is_stamped_for_its_own_context(
    engine: Engine,
) -> None:
    tenant_id = uuid.uuid4()
    with engine.connect() as connection:
        with tenant_scope(tenant_id):
            assert _settings(connection)[0] == str(tenant_id)
            connection.commit()
            # Transaction-local values ended with the commit; the next
            # transaction must be stamped again for the same context.
            assert _settings(connection)[0] == str(tenant_id)
            connection.commit()
        assert _settings(connection) == ("", "", "")


def test_a_rolled_back_savepoint_restamps_on_the_next_statement(engine: Engine) -> None:
    outer, inner = uuid.uuid4(), uuid.uuid4()
    with engine.connect() as connection, tenant_scope(outer):
        assert _settings(connection)[0] == str(outer)
        savepoint = connection.begin_nested()
        with tenant_scope(inner):
            assert _settings(connection)[0] == str(inner)
        savepoint.rollback()
        assert _settings(connection)[0] == str(outer)


def test_a_savepoint_rolled_back_inside_its_scope_restamps_that_scope(engine: Engine) -> None:
    outer, inner = uuid.uuid4(), uuid.uuid4()
    with engine.connect() as connection, tenant_scope(outer):
        assert _settings(connection)[0] == str(outer)
        savepoint = connection.begin_nested()
        with tenant_scope(inner):
            assert _settings(connection)[0] == str(inner)
            savepoint.rollback()
            # Postgres restored the parent's value; the caller is still inner.
            assert _settings(connection)[0] == str(inner)


def test_autocommit_connections_are_cleared_when_returned_to_the_pool(
    database_url: str,
) -> None:
    engine = create_engine(database_url, pool_size=1, max_overflow=0)
    try:
        tenant_id = uuid.uuid4()
        with tenant_scope(tenant_id):
            with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
                assert _settings(connection)[0] == str(tenant_id)
        # Read through the driver directly so no stamping runs first: this
        # observes what checkin left on the pooled connection.
        raw = engine.raw_connection()
        try:
            cursor = raw.cursor()
            cursor.execute("SELECT current_setting('lodge.tenant_id', true)")
            leftover = cursor.fetchone()[0]
        finally:
            raw.close()
        assert leftover in ("", None)
    finally:
        engine.dispose()


def test_runtime_sessions_use_a_role_that_cannot_bypass_row_security(engine: Engine) -> None:
    with Session(engine) as session:
        role = session.execute(
            text(
                "SELECT r.rolname, r.rolsuper, r.rolbypassrls, r.rolcreaterole "
                "FROM pg_roles r WHERE r.rolname = current_user"
            )
        ).one()
        assert role == (RUNTIME_ROLE, False, False, False)
        # Temporary tables are the session's own and die with it; owning a
        # permanent relation would exempt the role from its policies.
        owns = session.execute(
            text(
                "SELECT count(*) FROM pg_class "
                "WHERE relowner = current_user::regrole AND relpersistence <> 't'"
            )
        ).scalar_one()
        assert owns == 0
        can_truncate = session.execute(
            text("SELECT has_table_privilege(current_user, 'entities', 'TRUNCATE')")
        ).scalar_one()
        assert can_truncate is False


def test_provisioning_is_idempotent_and_covers_tables_created_later(database_url: str) -> None:
    owner = create_engine(database_url)
    probe = f"rls_default_privilege_probe_{uuid.uuid4().hex[:8]}"
    try:
        provision_app_role(owner, RUNTIME_ROLE)
        provision_app_role(owner, RUNTIME_ROLE)
        with owner.begin() as connection:
            connection.execute(text(f"CREATE TABLE {probe} (id int PRIMARY KEY)"))
        with owner.connect() as connection:
            granted = connection.execute(
                text(
                    "SELECT has_table_privilege(:role, :table, 'SELECT'), "
                    "has_table_privilege(:role, :table, 'INSERT'), "
                    "has_table_privilege(:role, :table, 'TRUNCATE')"
                ),
                {"role": RUNTIME_ROLE, "table": probe},
            ).one()
        assert tuple(granted) == (True, True, False)
    finally:
        with owner.begin() as connection:
            connection.execute(text(f"DROP TABLE IF EXISTS {probe}"))
        owner.dispose()


def test_provisioning_rejects_an_unsafe_role_name(database_url: str) -> None:
    owner = create_engine(database_url)
    try:
        with pytest.raises(ValueError):
            provision_app_role(owner, 'lodge_app"; DROP TABLE entities; --')
    finally:
        owner.dispose()


def test_a_failed_statement_rolls_back_cleanly_and_the_next_statement_restamps(
    engine: Engine,
) -> None:
    tenant_id = uuid.uuid4()
    with engine.connect() as connection, tenant_scope(tenant_id):
        savepoint = connection.begin_nested()
        with pytest.raises(Exception):
            connection.execute(text("SELECT 1 / 0"))
        # Rolling back an aborted savepoint must not trip over stamping.
        savepoint.rollback()
        assert _settings(connection)[0] == str(tenant_id)


def test_provisioning_covers_schemas_owned_by_another_role(database_url: str) -> None:
    # Postgres 15+ makes pg_database_owner own ``public``; the migration role
    # owns the tables inside it. Provisioning must still grant them.
    owner = create_engine(database_url)
    suffix = uuid.uuid4().hex[:8]
    schema, other = f"rls_foreign_schema_{suffix}", f"rls_schema_owner_{suffix}"
    try:
        with owner.begin() as connection:
            connection.execute(text(f"CREATE ROLE {other} NOLOGIN"))
            connection.execute(text(f"CREATE SCHEMA {schema} AUTHORIZATION {other}"))
            connection.execute(text(f"GRANT CREATE, USAGE ON SCHEMA {schema} TO current_user"))
            connection.execute(text(f"CREATE TABLE {schema}.probe (id int)"))
        assert schema in provision_app_role(owner, RUNTIME_ROLE)
        with owner.connect() as connection:
            granted = connection.execute(
                text("SELECT has_table_privilege(:role, :table, 'SELECT')"),
                {"role": RUNTIME_ROLE, "table": f"{schema}.probe"},
            ).scalar_one()
        assert granted is True
    finally:
        with owner.begin() as connection:
            connection.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
            connection.execute(text(f"DROP OWNED BY {other}"))
            connection.execute(text(f"DROP ROLE IF EXISTS {other}"))
        owner.dispose()


def test_reprovisioning_without_a_password_keeps_an_existing_login(database_url: str) -> None:
    owner = create_engine(database_url)
    role = f"rls_login_probe_{uuid.uuid4().hex[:8]}"
    try:
        provision_app_role(owner, role, "first-password")
        provision_app_role(owner, role)
        with owner.connect() as connection:
            can_login = connection.execute(
                text("SELECT rolcanlogin FROM pg_roles WHERE rolname = :role"), {"role": role}
            ).scalar_one()
        assert can_login is True
        with owner.connect() as connection:
            stored = connection.execute(
                text("SELECT rolpassword FROM pg_authid WHERE rolname = :role"), {"role": role}
            ).scalar_one()
        # Hashed by libpq before it is sent, never stored or logged in plain text.
        assert stored.startswith("SCRAM-SHA-256$")
    finally:
        with owner.begin() as connection:
            connection.execute(text(f"DROP OWNED BY {role}"))
            connection.execute(text(f"DROP ROLE IF EXISTS {role}"))
        owner.dispose()


def test_a_catalog_schema_bootstrapped_after_provisioning_reaches_the_runtime(
    database_url: str, tmp_path
) -> None:
    from urllib.parse import quote

    from backend.config import Settings
    from backend.core.tables.iceberg.catalog import get_catalog

    schema = f"iceberg_grant_probe_{uuid.uuid4().hex[:8]}"
    runtime_url = f"{database_url}?options={quote(f'-c role={RUNTIME_ROLE}')}"
    cfg = Settings(
        iceberg_enabled=True,
        object_storage_backend="local",
        object_storage_local_root=str(tmp_path / "objstore"),
        iceberg_catalog_schema=schema,
        iceberg_catalog_name="lodge_grant_probe",
        database_url=runtime_url,
        database_migration_url=database_url,
    )
    owner = create_engine(database_url)
    try:
        catalog = get_catalog(cfg)
        try:
            # Served as the runtime role: reads the owner-created bookkeeping tables.
            assert catalog.list_namespaces() == []
        finally:
            catalog.engine.dispose()
    finally:
        with owner.begin() as connection:
            connection.execute(text(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE'))
        owner.dispose()


def test_a_role_admin_creates_the_role_when_the_owner_cannot(database_url: str) -> None:
    # Managed Postgres: the schema owner lacks CREATEROLE and a separate server
    # admin holds it. The admin creates the role; the owner still grants.
    suffix = uuid.uuid4().hex[:8]
    owner_role, admin_role, app_role = (
        f"rls_owner_{suffix}",
        f"rls_admin_{suffix}",
        f"rls_app_{suffix}",
    )
    schema = f"rls_owned_{suffix}"
    # A server where this owner owns every schema: the shared test database has others.
    server = create_engine(database_url, isolation_level="AUTOCOMMIT")
    managed = f"lodge_test_managed_{suffix}"
    with server.connect() as connection:
        connection.execute(text(f'CREATE DATABASE "{managed}"'))
    managed_url = server.url.set(database=managed)
    superuser = create_engine(managed_url)
    with superuser.begin() as connection:
        database = connection.execute(text("SELECT current_database()")).scalar_one()
        connection.execute(text(f"CREATE ROLE {owner_role} NOLOGIN NOCREATEROLE"))
        connection.execute(text(f"CREATE ROLE {admin_role} NOLOGIN CREATEROLE"))
        connection.execute(
            text(
                f'GRANT CONNECT, TEMPORARY ON DATABASE "{database}" TO {owner_role} '
                "WITH GRANT OPTION"
            )
        )
        connection.execute(text(f"CREATE SCHEMA {schema} AUTHORIZATION {owner_role}"))
        connection.execute(text(f"CREATE TABLE {schema}.probe (id int)"))
        connection.execute(text(f"ALTER TABLE {schema}.probe OWNER TO {owner_role}"))
    owner = create_engine(managed_url, connect_args={"options": f"-c role={owner_role}"})
    admin = create_engine(managed_url, connect_args={"options": f"-c role={admin_role}"})
    try:
        with pytest.raises(DBAPIError, match="create role"):
            provision_app_role(owner, app_role, "split-password")
        schemas = provision_app_role(owner, app_role, "split-password", role_admin_engine=admin)
        assert schemas == [schema]
        with superuser.connect() as connection:
            login, stored = connection.execute(
                text("SELECT rolcanlogin, rolpassword FROM pg_authid WHERE rolname = :r"),
                {"r": app_role},
            ).one()
            can_read = connection.execute(
                text("SELECT has_table_privilege(:r, :t, 'SELECT')"),
                {"r": app_role, "t": f"{schema}.probe"},
            ).scalar_one()
        assert login is True
        assert stored.startswith("SCRAM-SHA-256$")
        assert can_read is True
    finally:
        owner.dispose()
        admin.dispose()
        with superuser.begin() as connection:
            connection.execute(text(f"DROP SCHEMA IF EXISTS {schema} CASCADE"))
            if connection.execute(
                text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": app_role}
            ).first():
                # The owner granted these, and only the grantor may revoke them.
                connection.execute(text(f"SET LOCAL ROLE {owner_role}"))
                connection.execute(text(f'REVOKE ALL ON DATABASE "{database}" FROM {app_role}'))
                connection.execute(text("SET LOCAL ROLE NONE"))
            for role in (app_role, owner_role, admin_role):
                connection.execute(text(f"DROP OWNED BY {role}"))
                connection.execute(text(f"DROP ROLE IF EXISTS {role}"))
        superuser.dispose()
        with server.connect() as connection:
            connection.execute(text(f'DROP DATABASE IF EXISTS "{managed}" WITH (FORCE)'))
        server.dispose()
