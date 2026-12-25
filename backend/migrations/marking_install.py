"""Restart-safe preparation and short trigger installs for revisions 0703/0704."""

from __future__ import annotations

import re
from pathlib import Path

from alembic.operations import Operations
from sqlalchemy import text

from backend.migrations.lock_retry import execute_with_lock_retries

_PREPARED = "-- migration: prepared schema"
_HOT_STEP = "-- migration: hot step"
_TRIGGER = re.compile(r"^CREATE TRIGGER \w+\b.*?;", re.MULTILINE | re.DOTALL)
_MARKERS = """
CREATE TABLE IF NOT EXISTS lodge_private.marking_migration_preparations (
    revision text PRIMARY KEY CHECK(revision IN ('0703','0704')),
    prepared_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
ALTER TABLE lodge_private.marking_migration_preparations ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON lodge_private.marking_migration_preparations FROM PUBLIC;
"""


# These references would otherwise lock the live parent tables for the entire
# schema preparation. Add each FK after that transaction commits instead.
_FOREIGN_KEYS = {
    "0703": (
        ("steward_markings", "project_id", "projects", "CASCADE"),
        ("steward_markings", "key_id", "access_keys", None),
        ("marking_operator_audit", "project_id", "projects", "CASCADE"),
    ),
    "0704": (
        ("marking_retirement_evidence", "project_id", "projects", "CASCADE"),
        ("legacy_marking_keys", "project_id", "projects", "CASCADE"),
        ("legacy_marking_keys", "dimension_id", "access_dimensions", None),
        ("legacy_marking_keys", "plain_key", "access_keys", None),
        ("legacy_marking_keys", "sealed_key", "access_keys", None),
        ("legacy_marking_keys", "column_key", "access_keys", None),
        ("marking_source_transfers", "actor_id", "users", "SET NULL"),
    ),
}


def _foreign_key_steps(revision: str) -> list[str]:
    steps = []
    for table, column, parent, on_delete in _FOREIGN_KEYS[revision]:
        constraint = f"{table}_{column}_fkey"
        suffix = f" ON DELETE {on_delete}" if on_delete else ""
        steps.append(f"""
            DO $foreign_key$ BEGIN
                IF NOT EXISTS(SELECT 1 FROM pg_constraint
                    WHERE conrelid='lodge_private.{table}'::regclass
                      AND conname='{constraint}') THEN
                    ALTER TABLE lodge_private.{table} ADD CONSTRAINT {constraint}
                        FOREIGN KEY({column}) REFERENCES public.{parent}(id){suffix};
                END IF;
            END $foreign_key$;
        """)
    return steps


def install_marking_revision(
    operations: Operations,
    revision: str,
    files: tuple[str, ...],
    *,
    final_files: tuple[str, ...],
    trigger_count: int,
) -> None:
    """Commit one preparation, replace triggers separately, then convert atomically.

    The prepared marker commits with all non-idempotent schema and function
    patches. A failed trigger install resumes there; a failed conversion rolls
    back with its Alembic version, so no data-conversion journal is needed.
    """
    directory = Path(__file__).parent / "sql"
    preparations: list[str] = []
    hot_steps: list[str] = []
    triggers: list[str] = []
    for filename in files:
        source = (directory / filename).read_text()
        if _PREPARED in source:
            hot, source = source.split(_PREPARED)
            hot_steps.extend(part.strip() for part in hot.split(_HOT_STEP) if part.strip())
        triggers.extend(
            match.group().replace("CREATE TRIGGER", "CREATE OR REPLACE TRIGGER", 1)
            for match in _TRIGGER.finditer(source)
        )
        preparations.append(_TRIGGER.sub("", source))
    if len(triggers) != trigger_count:
        raise RuntimeError(f"Marking trigger inventory changed in {revision}")
    operations.execute(_MARKERS)
    prepared = operations.get_bind().scalar(
        text(
            "SELECT EXISTS(SELECT 1 FROM lodge_private.marking_migration_preparations "
            "WHERE revision=:revision)"
        ),
        {"revision": revision},
    )
    if not prepared:
        execute_with_lock_retries(operations, hot_steps)
        for source in preparations:
            operations.execute(source)
        operations.get_bind().execute(
            text(
                "INSERT INTO lodge_private.marking_migration_preparations(revision) "
                "VALUES(:revision)"
            ),
            {"revision": revision},
        )
    # Entering this helper's autocommit block commits the preparation marker.
    # Each trigger then releases its hot-table lock before the next install.
    execute_with_lock_retries(operations, [*_foreign_key_steps(revision), *triggers])
    for filename in final_files:
        operations.execute((directory / filename).read_text())
