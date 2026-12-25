"""Build a dedicated pytest database from production migrations."""

from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.engine import Engine, make_url
from sqlmodel import SQLModel, create_engine

from backend.core.db.app_role import DEFAULT_APP_ROLE

# Tests run as the non-owner runtime role, as production does with a
# separate role, so missing grants and owner-only statements fail in tests.
RUNTIME_ROLE = DEFAULT_APP_ROLE


def migrate_test_database(database_url: str) -> None:
    """Reset only a named test database, then apply the complete migration chain."""
    target = make_url(database_url)
    database = target.database or ""
    if re.search(r"(^|_)test($|_)", database) is None:
        raise RuntimeError(f"refusing to reset a database not named for tests: {database!r}")
    app_url = os.environ.get("LODGE_DATABASE_URL")
    if app_url:
        app = make_url(app_url)
        if target.database == app.database:
            raise RuntimeError("TEST_DATABASE_URL must not point at LODGE_DATABASE_URL")

    engine = create_engine(database_url, connect_args={"options": "-c timezone=UTC"})
    try:
        with engine.connect() as conn:
            tables = conn.execute(
                text(
                    "SELECT n.nspname, c.relname FROM pg_class c "
                    "JOIN pg_namespace n ON n.oid = c.relnamespace "
                    "WHERE n.nspname IN ('public', 'lodge_private') "
                    "AND c.relkind IN ('r', 'p') AND NOT EXISTS ("
                    "SELECT 1 FROM pg_depend d WHERE d.classid = 'pg_class'::regclass "
                    "AND d.objid = c.oid AND d.deptype = 'e') "
                    "ORDER BY n.nspname, c.relname"
                )
            ).all()
        # One schema-wide cascade exhausts the default PostgreSQL lock table
        # once the migrated schema contains thousands of dependent objects.
        # Release each relation's locks before dropping the remaining objects.
        quote = engine.dialect.identifier_preparer.quote
        for schema, table in tables:
            with engine.begin() as conn:
                conn.execute(text(f"DROP TABLE IF EXISTS {quote(schema)}.{quote(table)} CASCADE"))
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA IF EXISTS lodge_private CASCADE"))
        with engine.begin() as conn:
            conn.execute(text("DROP SCHEMA public CASCADE"))
            conn.execute(text("CREATE SCHEMA public"))
    finally:
        engine.dispose()

    repository = Path(__file__).resolve().parents[3]
    migrated = subprocess.run(
        [
            sys.executable,
            "-m",
            "alembic",
            "-c",
            "backend/alembic.ini",
            "upgrade",
            # A run can stop at a revision to prove the code works against a schema
            # that is only partly migrated, as during a rolling release.
            os.environ.get("LODGE_TEST_MIGRATE_TARGET", "head"),
        ],
        cwd=repository,
        env={
            **os.environ,
            "DATABASE_URL": database_url,
            "LODGE_DATABASE_URL": database_url,
            # Migrations prefer the owner URL; it must name the test database too.
            "LODGE_DATABASE_MIGRATION_URL": database_url,
        },
        capture_output=True,
        text=True,
    )
    if migrated.returncode:
        raise RuntimeError(
            f"test database migration failed (exit {migrated.returncode}):\n"
            f"{migrated.stdout}\n{migrated.stderr}"
        )


#: Probe models that exist only in pytest, outside Alembic.
TEST_ONLY_TABLES = frozenset({"runtime_lifecycle_probe_runs"})


def create_test_tables(engine: Engine) -> None:
    """Install the probe models in ``TEST_ONLY_TABLES``."""
    for name in sorted(TEST_ONLY_TABLES):
        probe = SQLModel.metadata.tables.get(name)
        if probe is not None:
            probe.create(engine, checkfirst=True)
