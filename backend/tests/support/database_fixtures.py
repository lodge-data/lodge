"""Migrated runtime database fixtures and their explicit fixture-reader identity."""

from __future__ import annotations

import hashlib
import os
import secrets
import shutil
import tempfile
import uuid
from collections.abc import Iterator
from pathlib import Path
from typing import Any, Optional

import pytest
from docker.errors import ImageNotFound
from sqlalchemy import event, text
from sqlalchemy import text as sa_text
from sqlalchemy.engine import Engine, make_url
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, create_engine
from testcontainers.core.image import DockerImage
from testcontainers.postgres import PostgresContainer

from backend.core.db.app_role import provision_app_role
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.security.sql_safety import quote_ident
from backend.tests.support.schema_seeds import install_merge_triggers, seed_edge_type_registry
from backend.tests.support.test_database import (
    RUNTIME_ROLE,
    create_test_tables,
    migrate_test_database,
)

DEFAULT_TEST_TENANT_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")

# The reader every fixture session runs as: a deployment administrator (no tenant), who
# the project-read policy admits to every project through ``principal_readable_projects``.
# A fixture session reads many projects, which no guest or app reader may.
FIXTURE_READER_ID = uuid.UUID("00000000-0000-4000-8000-0000000000fe")
FIXTURE_READER = AccessPrincipal("user", str(FIXTURE_READER_ID))


def ensure_fixture_reader(owner_engine: Engine) -> None:
    """Insert the fixture reader once per test database."""
    with owner_engine.begin() as connection:
        connection.execute(
            sa_text(
                "INSERT INTO users (id, tenant_id, email, display_name, is_admin, "
                "force_password_change, created_at, updated_at) "
                "VALUES (:id, NULL, 'fixture-reader@test.local', 'Fixture reader', true, "
                "false, now(), now()) ON CONFLICT (id) DO NOTHING"
            ),
            {"id": FIXTURE_READER_ID},
        )


# ---------------------------------------------------------------------------
# Postgres container + engine
# ---------------------------------------------------------------------------


_BUILTIN_ROLE_INSERT = (
    "INSERT INTO role_definitions (id, tenant_id, project_id, scope, key, name, "
    "description, capabilities, builtin, public_label, grants_project_read, "
    "created_at, updated_at) "
    "VALUES (gen_random_uuid(), :tenant_id, NULL, 'project', :key, :name, "
    ":description, '[]'::jsonb, true, :public_label, true, now(), now()) "
    "ON CONFLICT ON CONSTRAINT uq_role_definition_tenant_project_key DO NOTHING"
)


def _seed_builtin_roles(executor: Any, tenant_id: Optional[uuid.UUID]) -> None:
    """Insert the built-in ``role_definitions`` rows for one tenant.

    ``tenant_id=None`` seeds the NULL-tenant built-ins that legacy rows and most
    unit tests resolve against. One statement covers both because a bound ``None``
    is SQL ``NULL``, so the hook and the setup path cannot drift in their columns.

    Keys, labels and derived ``public_label`` come from the same constants
    production seeds from, so they cannot drift from it either.
    """
    from backend.core.authz.builtin_roles import (
        BUILTIN_ROLE_CAPABILITIES,
        BUILTIN_ROLE_KEYS,
        BUILTIN_ROLE_LABELS,
        public_label_for,
    )

    for key in BUILTIN_ROLE_KEYS:
        name, description = BUILTIN_ROLE_LABELS[key]
        executor.execute(
            sa_text(_BUILTIN_ROLE_INSERT),
            {
                "tenant_id": tenant_id,
                "key": key,
                "name": name,
                "description": description,
                "public_label": public_label_for(BUILTIN_ROLE_CAPABILITIES[key]),
            },
        )


def _seed_builtin_roles_for_new_tenants() -> None:
    """Give every tenant a test creates its built-in role rows.

    Grants reference ``role_definitions`` rather than storing a role name, so
    ``add_member(role="admin")`` resolves the row for that tenant and fails if it
    is missing. Production cannot hit that: ``modules.tenants.service.create_tenant``
    seeds the built-ins, and migrations 0439/0446 backfilled every tenant that
    already existed.

    Tests construct ``Tenant`` rows directly and bypass that path. Without
    this hook, those fixture tenants have no roles.
    """
    from sqlalchemy import event

    from backend.models.tenants.tenants import Tenant

    if getattr(_seed_builtin_roles_for_new_tenants, "_installed", False):
        return

    @event.listens_for(Tenant, "after_insert")
    def _seed(mapper, connection, target):  # noqa: ANN001, ARG001
        # A test with its own SQLite engine creates only the tables it needs.
        if connection.dialect.name != "postgresql":
            return
        # Written through the same connection as the insert, so a rolled-back
        # test tenant takes its roles with it.
        _seed_builtin_roles(connection, target.id)

    _seed_builtin_roles_for_new_tenants._installed = True  # type: ignore[attr-defined]


def _seed_fixture_tenant_builtin_roles(engine: Engine) -> None:
    """Seed the two tenants no ORM ``Tenant`` insert ever covers.

    ``None`` is the legacy NULL-tenant shape. ``DEFAULT_TEST_TENANT_ID`` is the
    constant the ``project`` fixture stamps onto rows; its Tenant row comes from
    ``_seed_default_test_tenant``'s raw insert, so the after-insert hook cannot
    fire for it and every grant against a fixture project would fail to resolve
    a role.
    """
    with engine.begin() as conn:
        for tenant_id in (None, DEFAULT_TEST_TENANT_ID):
            _seed_builtin_roles(conn, tenant_id)


def _database_image() -> str:
    """Build ``docker/postgres/Dockerfile`` once; later runs reuse the tagged image."""
    repository = Path(__file__).resolve().parents[3]
    dockerfile = repository / "docker" / "postgres" / "Dockerfile"
    tag = "lodge-test-postgres:" + hashlib.sha256(dockerfile.read_bytes()).hexdigest()[:12]
    # The Dockerfile copies only the licence, so the context leaves the repository out.
    with tempfile.TemporaryDirectory(prefix="lodge-test-postgres-") as context:
        image = DockerImage(path=context, tag=tag, clean_up=False)
        try:
            image.get_docker_client().client.images.get(tag)
        except ImageNotFound:
            shutil.copy(dockerfile, context)
            shutil.copy(repository / "LICENSE", context)
            image.build()
    return tag


@pytest.fixture(scope="session")
def database_url() -> Iterator[str]:
    """Resolve a Postgres URL for the test suite.

    Priority:
    1. `TEST_DATABASE_URL` env var (CI sets this against a service container)
    2. Testcontainers Postgres (local dev — needs Docker), on Lodge's own
       database image: the migrations need its PostGIS as well as pgvector
    """
    env_url = os.environ.get("TEST_DATABASE_URL")
    if env_url:
        app_url = os.environ.get("LODGE_DATABASE_URL")
        if app_url and make_url(env_url) == make_url(app_url):
            raise RuntimeError(
                "TEST_DATABASE_URL must not point at LODGE_DATABASE_URL; "
                "pytest resets its test schema"
            )
        yield env_url
        return
    with PostgresContainer(_database_image(), dbname="lodge_test") as container:
        yield container.get_connection_url()


def _seed_default_test_tenant(engine: Engine) -> None:
    """Insert the active Tenant row behind ``DEFAULT_TEST_TENANT_ID``.

    Production gets this row from migration 0265. Metering admission refuses
    every operation for a tenant with no active row
    (``AdmissionRefused: tenant_unavailable``). Committed once per session
    rather than per test because admission opens its own sessions, which cannot
    see rows inside a test's rolled-back transaction.
    """
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO tenants (id, name, slug, display_name, status, "
                "settings_json, created_at, updated_at) "
                "VALUES (:id, 'Default Tenant', 'default', 'Default Tenant', "
                "'active', '{}'::jsonb, now(), now()) ON CONFLICT DO NOTHING"
            ),
            {"id": DEFAULT_TEST_TENANT_ID},
        )


#: The shared engine and the schema revision it holds, once a test has asked for it.
_shared_schema: dict[Engine, Optional[str]] = {}


def _shared_revision(engine: Engine) -> Optional[str]:
    try:
        with engine.connect() as connection:
            versions = connection.execute(text("SELECT version_num FROM public.alembic_version"))
            return ",".join(versions.scalars())
    except DBAPIError:
        return None


@pytest.fixture(scope="module", autouse=True)
def shared_schema_revision_is_kept(request: pytest.FixtureRequest) -> Iterator[None]:
    """Fail the module that migrates the database every later module shares.

    One small query per module, and none before the shared database exists. Tests of
    migrations use their own database: ``database_at_revision`` in
    ``backend/tests/support/historical_access.py``, or the fixtures in
    ``backend/tests/support/isolated_reader_fixtures.py``.
    """
    yield
    for engine, expected in list(_shared_schema.items()):
        actual = _shared_revision(engine)
        if actual != expected:
            # Only the module that changed it is named, not every module after it.
            _shared_schema[engine] = actual
            pytest.fail(
                f"{request.node.nodeid} left the shared test database at schema revision "
                f"{actual}, not {expected}. Migrate a disposable database instead "
                "(backend/tests/support/historical_access.py).",
                pytrace=False,
            )


#: Connection options of the runtime role every test runs as.
_RUNTIME_OPTIONS = f"-c timezone=UTC -c role={RUNTIME_ROLE}"


def _reset_connection(dbapi_connection: Any, _record: Any, _proxy: Any) -> None:
    """Hand every test a clean connection, whatever the previous borrower left.

    ``owner_role`` and tests that ``SET ROLE`` restore the role in a statement
    that a later rollback undoes, which returned the connection to the pool as
    the owner. The owner bypasses row security, so the next test on that
    connection saw rows the runtime role cannot (an access refresh barrier,
    say) and passed or failed by pool order. A ``SET search_path`` to a private
    schema leaks the same way, and hides every shared table from later tests.
    Both statements return to the connect options.
    """
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("RESET ALL; RESET ROLE")
    finally:
        cursor.close()
    dbapi_connection.commit()


@pytest.fixture(scope="session")
def engine(database_url: str) -> Iterator[Engine]:
    """Rebuild a dedicated test schema with the same migrations as production."""
    # Every selection starts from the migrated schema, including SQL functions,
    # views, and indexes that ORM metadata cannot create.
    migrate_test_database(database_url)
    # Schema setup runs as the owner, like migrations in production. Tests then
    # run as the non-owner runtime role so missing grants and owner-only
    # statements fail here instead of in a deployment.
    owner = create_engine(database_url, connect_args={"options": "-c timezone=UTC"})
    try:
        create_test_tables(owner)
        install_merge_triggers(owner)
        seed_edge_type_registry(owner)
        _seed_default_test_tenant(owner)
        _seed_fixture_tenant_builtin_roles(owner)
        provision_app_role(owner, RUNTIME_ROLE)
    finally:
        owner.dispose()
    engine = create_engine(
        database_url,
        pool_size=5,
        max_overflow=5,
        connect_args={"options": _RUNTIME_OPTIONS},
    )
    event.listen(engine, "checkout", _reset_connection)
    _seed_builtin_roles_for_new_tenants()
    # Owner-level maintenance (VACUUM, CHECKPOINT, backups) resolves the owner
    # URL from settings; pin it to the test database so it can never reach the
    # application database the environment points at.
    from backend.config import settings as app_settings

    previous_owner_url = app_settings.database_migration_url
    app_settings.database_migration_url = database_url
    # Code that builds its own engine from the runtime URL (the Iceberg
    # catalog) must reach the test database as the runtime role, never the
    # configured default database.
    previous_runtime_url = app_settings.database_url
    app_settings.database_url = (
        make_url(database_url)
        .update_query_dict({"options": _RUNTIME_OPTIONS})
        .render_as_string(hide_password=False)
    )
    # The lineage registry caches the seeded set in-process. Tests run
    # in a fresh process so the cache is empty on import, but if a
    # prior test cleared and re-seeded we want the next test to
    # re-read instead of re-using stale state.
    from backend.modules.lineage.registry import clear_registry_cache

    clear_registry_cache()
    _shared_schema[engine] = _shared_revision(engine)

    yield engine

    _shared_schema.pop(engine)
    app_settings.database_migration_url = previous_owner_url
    app_settings.database_url = previous_runtime_url
    engine.dispose()


@pytest.fixture(scope="session")
def owner_engine(engine: Engine, database_url: str) -> Iterator[Engine]:
    """The schema owner, for tests whose subject is schema work.

    Migration round trips and isolated-schema builds are what the migration
    role does in production; everything else runs on ``engine``, the runtime
    role.
    """
    owner = create_engine(database_url, connect_args={"options": "-c timezone=UTC"})
    event.listen(owner, "checkout", _reset_connection)
    yield owner
    owner.dispose()


@pytest.fixture
def runtime_database_url(owner_engine: Engine, database_url: str) -> Iterator[str]:
    """A real non-owner login; an owner connection with SET ROLE can reset its role."""
    role = "lodge_access_test_" + uuid.uuid4().hex
    password = secrets.token_urlsafe(32)
    provision_app_role(owner_engine, role, password=password)
    url = (
        make_url(database_url)
        .set(username=role, password=password)
        .difference_update_query(["options", "role"])
    )
    try:
        yield url.render_as_string(hide_password=False)
    finally:
        with owner_engine.begin() as connection:
            connection.execute(text(f"DROP OWNED BY {quote_ident(role)}"))
            connection.execute(text(f"DROP ROLE {quote_ident(role)}"))


@pytest.fixture
def db_session(
    engine: Engine, owner_engine: Engine, monkeypatch: pytest.MonkeyPatch
) -> Iterator[Session]:
    """Per-test session wrapped in a savepoint that always rolls back.

    Uses SQLAlchemy 2.x `join_transaction_mode="create_savepoint"`: we
    hold an outer transaction at the connection level, and the session
    auto-creates a savepoint around every commit(). At teardown we
    rollback the outer transaction and every nested write goes with it.
    Fast, fully isolated, no event-listener dance.
    """
    connection = engine.connect()
    transaction = connection.begin()
    session = Session(bind=connection, join_transaction_mode="create_savepoint")
    from backend.core.db import session as db_session_module

    monkeypatch.setattr(db_session_module, "_session_factory", lambda: Session(engine))
    _route_control_sessions_to_test_factory(monkeypatch)
    # Fixture construction is an explicit, uncleared reader. HTTP middleware clears
    # it and authentication stamps the actual request actor.
    ensure_fixture_reader(owner_engine)
    with principal_scope(FIXTURE_READER):
        try:
            yield session
        finally:
            session.close()
            if transaction.is_active:
                transaction.rollback()
            connection.close()


@pytest.fixture(autouse=True)
def isolated_access_principal() -> Iterator[None]:
    """An engine-only test starts without an identity; scoped fixtures opt in."""
    with principal_scope(None):
        yield


def _route_control_sessions_to_test_factory(monkeypatch: pytest.MonkeyPatch) -> None:
    from backend.core.db import session as db_session_module

    monkeypatch.setattr(
        db_session_module, "_control_session_factory", db_session_module.get_session
    )
