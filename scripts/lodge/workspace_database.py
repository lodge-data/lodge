"""Postgres setup for isolated Lodge workspaces."""

from __future__ import annotations

import os
import subprocess

PSQL_HOST = os.environ.get("LODGE_PG_HOST", "127.0.0.1")
PSQL_PORT = os.environ.get("LODGE_PG_PORT", "5432")
# Without -d, psql defaults to an often-missing database named after the OS user.
MAINTENANCE_DB = os.environ.get("LODGE_PG_MAINTENANCE_DB", "postgres")


def psql(sql: str, database: str | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["psql", "-h", PSQL_HOST, "-p", PSQL_PORT, "-d", database or MAINTENANCE_DB, "-tAc", sql],
        capture_output=True,
        text=True,
    )


def postgres_is_up() -> bool:
    return psql("select 1").returncode == 0


def clone_database(name: str) -> str:
    """Clone the migrated app database and create an empty pytest database.

    Pytest owns its schema through ``SQLModel.metadata.create_all/drop_all``.
    A migrated clone retains database views that depend on those tables, so
    ``drop_all`` fails at teardown even when every test passes.
    """

    template = os.environ.get("LODGE_DB_TEMPLATE", "lodge_workspace_template")
    database = f"lodge_ws_{name}".replace("-", "_")
    if not postgres_is_up():
        return "postgres unreachable; skipped (run `lodge workspace db NAME` later)"
    exists = psql(f"select 1 from pg_database where datname='{template}'")
    if exists.stdout.strip() != "1":
        return (
            f"no template database '{template}'; create one with "
            "`lodge workspace db-template` once"
        )
    for target, source in ((database, template), (f"{database}_test", "template0")):
        subprocess.run(
            ["dropdb", "--if-exists", "-h", PSQL_HOST, "-p", PSQL_PORT, target],
            capture_output=True,
            text=True,
        )
        created = subprocess.run(
            ["createdb", "-h", PSQL_HOST, "-p", PSQL_PORT, "-T", source, target],
            capture_output=True,
            text=True,
        )
        if created.returncode != 0:
            return f"database creation failed for {target}: {created.stderr.strip()[:120]}"
    return f"cloned {template} -> {database}; empty test database {database}_test"
