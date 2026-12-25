"""The pg_dump invocation: which role dumps, with what argv, and a preflight.

A dump must contain every row. Row-level security applies to a role that does
not own a table, and to the owner itself on a table with FORCE ROW LEVEL
SECURITY; pg_dump refuses such tables (or, with --enable-row-security, dumps
them filtered). ``LODGE_BACKUP_DATABASE_URL`` names a dedicated role with
BYPASSRLS for that reason; without it the schema owner dumps.

The preflight runs before pg_dump starts. pg_dump only discovers a blocked
table when it reaches it, after streaming most of the database, so a dump
that is going to fail would otherwise read hundreds of GB first.
"""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlparse

from sqlalchemy import create_engine, text
from sqlalchemy.pool import NullPool

from backend.config import settings
from backend.core.db.urls import backup_database_url

# Tables whose rows row-level security would hide from the connected role.
_BLOCKED_TABLES_SQL = text(
    """
    SELECT n.nspname || '.' || c.relname
    FROM pg_class c
    JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE c.relkind IN ('r', 'p')
      AND c.relrowsecurity
      AND (c.relforcerowsecurity OR NOT pg_has_role(current_user, c.relowner, 'USAGE'))
      AND NOT EXISTS (
          SELECT 1 FROM pg_roles r
          WHERE r.rolname = current_user AND (r.rolsuper OR r.rolbypassrls)
      )
    ORDER BY 1
    """
)


def assert_dump_role_reads_every_row() -> None:
    """Raise before dumping when row-level security would block or filter rows."""
    engine = create_engine(backup_database_url(), poolclass=NullPool)
    try:
        with engine.connect() as connection:
            blocked = list(connection.execute(_BLOCKED_TABLES_SQL).scalars())
    finally:
        engine.dispose()
    if blocked:
        raise RuntimeError(
            "pg_dump role cannot read every row; row-level security applies to "
            f"{', '.join(blocked)}. Set LODGE_BACKUP_DATABASE_URL to a role with BYPASSRLS."
        )


def build_pg_dump_command(output_path: Path | None) -> tuple[list[str], dict[str, str]]:
    """Construct the pg_dump argv and env for the backup role.

    ``output_path=None`` writes the dump to stdout, for streaming it straight
    to a remote store. Split out from create_backup so tests can assert on
    the command shape without having to run the real binary.
    """
    parsed = urlparse(backup_database_url())

    if not parsed.hostname:
        raise RuntimeError("Backup database URL has no hostname")
    if not parsed.username:
        raise RuntimeError("Backup database URL has no username")

    database = (parsed.path or "/").lstrip("/")
    if not database:
        raise RuntimeError("Backup database URL has no database name")

    env = os.environ.copy()
    if parsed.password:
        env["PGPASSWORD"] = parsed.password

    cmd = [
        settings.backup_pg_dump_bin,
        "-h",
        parsed.hostname,
        "-p",
        str(parsed.port or 5432),
        "-U",
        parsed.username,
        "-d",
        database,
        "--format=custom",
        "--no-owner",
        "--no-acl",
        # Managed Postgres providers can preinstall these optional PostGIS
        # extensions while denying the application role SELECT on their
        # provider-owned tables. Lodge does not use either extension; core
        # PostGIS remains in the dump. Excluding by extension (rather than by
        # schema) avoids dropping unrelated user objects from a shared schema.
        "--exclude-extension=postgis_tiger_geocoder",
        "--exclude-extension=postgis_topology",
    ]
    if output_path is not None:
        cmd += ["-f", str(output_path)]
    return cmd, env
