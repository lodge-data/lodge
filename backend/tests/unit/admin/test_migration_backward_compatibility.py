"""Migrations must be safe for a rolling deploy (expand/contract).

During any rolling or health-gated cutover, the OLD code keeps serving while
the new containers come up, so both versions run against the SAME schema for
a window. The deploy drain gate also keeps the worker on the previous release
for as long as it holds leased work. A migration that drops or renames
something the old code still uses (a column it selects, a function it calls)
fails that code for the length of the window. On Nov 15 2026,
``0888_access_serves_committed`` ran ``DROP FUNCTION
public.lodge_pending_access_projects()`` while the previous worker still
called it, and five pipeline runs failed with ``UndefinedFunction``.

The discipline is expand/contract:

  1. EXPAND   add the new object; deploy code that stops using the old one
              (keep a no-op shim of a removed function for one release)
  2. BACKFILL migrate the data
  3. CONTRACT a LATER migration, after the old code is fully gone, drops
              the old object

This test flags every contraction an ``upgrade()`` performs, through alembic
helpers, ``op.execute`` SQL or loaded ``backend/migrations/sql`` files (see
``backend.tests.support.migration_contractions``), so each one is a
deliberate, reviewed decision. Adding a migration to
``REVIEWED_CONTRACTIONS`` (``backend.tests.support.migration_contraction_reviews``)
is the reviewer asserting that the last application
caller of every object it removes was gone a release before it.
"""

from __future__ import annotations

import pathlib
import textwrap

import pytest

from backend.tests.support.migration_contraction_reviews import (
    GRANDFATHERED_HELPER_CONTRACTIONS,
    REVIEWED_CONTRACTIONS,
    SQL_FILES_NO_MIGRATION_LOADS,
    UNCONFIRMED_CONTRACTIONS,
)
from backend.tests.support.migration_contractions import (
    every_named_sql_file,
    sql_contractions,
    upgrade_contractions,
)

pytestmark = pytest.mark.unit

MIGRATIONS_DIR = pathlib.Path(__file__).resolve().parents[3] / "migrations"
VERSIONS_DIR = MIGRATIONS_DIR / "versions"


def _migration_files(versions_dir: pathlib.Path) -> list[pathlib.Path]:
    return sorted(p for p in versions_dir.glob("*.py") if p.name != "__init__.py")


def _contracting_migrations(versions_dir: pathlib.Path) -> list[str]:
    return [path.name for path in _migration_files(versions_dir) if upgrade_contractions(path)]


_ACKNOWLEDGED = [
    *REVIEWED_CONTRACTIONS,
    *UNCONFIRMED_CONTRACTIONS,
    *GRANDFATHERED_HELPER_CONTRACTIONS,
]


def _unacknowledged(versions_dir: pathlib.Path) -> list[str]:
    return [name for name in _contracting_migrations(versions_dir) if name not in _ACKNOWLEDGED]


@pytest.fixture(scope="module")
def contracting_migrations() -> list[str]:
    if not VERSIONS_DIR.is_dir():  # pragma: no cover - layout guard
        pytest.skip(f"migrations dir not found at {VERSIONS_DIR}")
    return _contracting_migrations(VERSIONS_DIR)


def test_new_migrations_avoid_unreviewed_contractions(contracting_migrations: list[str]) -> None:
    unreviewed = sorted(set(contracting_migrations) - set(_ACKNOWLEDGED))

    assert unreviewed == [], (
        f"Unreviewed contracting migration(s): {unreviewed}. During a deploy the previous "
        "release still runs against this schema, and the drained worker can stay on it for "
        "minutes. Keep the removed object (a no-op shim for a function) for one release and "
        "drop it in a later migration, or add the file to REVIEWED_CONTRACTIONS in "
        "backend/tests/support/migration_contraction_reviews.py with the "
        "release that removed its last caller. "
        + "; ".join(
            f"{name}: {', '.join(map(str, upgrade_contractions(VERSIONS_DIR / name)))}"
            for name in unreviewed
        )
    )


def test_every_acknowledged_migration_still_contracts(contracting_migrations: list[str]) -> None:
    """A stale entry would silently acknowledge a future migration of that name."""
    assert sorted(set(_ACKNOWLEDGED) - set(contracting_migrations)) == []


def test_acknowledgement_lists_do_not_overlap() -> None:
    assert len(_ACKNOWLEDGED) == len(set(_ACKNOWLEDGED))


def test_grandfathered_migrations_contract_only_through_alembic_helpers() -> None:
    raw_sql = [
        name
        for name in sorted(GRANDFATHERED_HELPER_CONTRACTIONS)
        if any(not c.kind.startswith("op.") for c in upgrade_contractions(VERSIONS_DIR / name))
    ]

    assert raw_sql == []


def test_every_sql_file_is_loaded_by_migration_code() -> None:
    """A file loaded some way this test cannot see would escape the ratchet."""
    on_disk = {path.name for path in (MIGRATIONS_DIR / "sql").glob("*.sql")}

    unnamed = on_disk - every_named_sql_file(MIGRATIONS_DIR) - set(SQL_FILES_NO_MIGRATION_LOADS)

    assert sorted(unnamed) == []
    assert sorted(set(SQL_FILES_NO_MIGRATION_LOADS) - on_disk) == []


# --- Detection of each contraction form -------------------------------------


@pytest.mark.parametrize(
    ("sql", "kind", "target"),
    [
        ("DROP FUNCTION public.lodge_pending_access_projects()", "DROP FUNCTION",
         "public.lodge_pending_access_projects"),
        ("drop function if exists lodge_private.f(uuid)", "DROP FUNCTION", "lodge_private.f"),
        ("DROP PROCEDURE p()", "DROP FUNCTION", "p"),
        ("DROP TABLE IF EXISTS document_templates CASCADE", "DROP TABLE", "document_templates"),
        ("DROP VIEW ontology_relationship_evidence", "DROP VIEW", "ontology_relationship_evidence"),
        ("DROP MATERIALIZED VIEW mv", "DROP VIEW", "mv"),
        ("DROP TYPE public.entity_search_terms", "DROP TYPE", "public.entity_search_terms"),
        ("ALTER TABLE t DROP COLUMN IF EXISTS c", "DROP COLUMN", "c"),
        ("ALTER TABLE t ADD COLUMN a int, DROP b", "ALTER TABLE ... DROP", "b"),
        ("ALTER TYPE public.lodge_entity_read_inputs DROP ATTRIBUTE pending", "DROP ATTRIBUTE",
         "pending"),
        ("ALTER TABLE t RENAME COLUMN a TO b", "RENAME MEMBER", "a"),
        ("ALTER TABLE simulation_environments RENAME TO project_branches", "RENAME",
         "simulation_environments"),
        ("ALTER FUNCTION public.f(text) RENAME TO g", "RENAME", "public.f"),
        ("ALTER FUNCTION public.f() SET SCHEMA lodge_private", "RENAME", "public.f"),
        ("ALTER VIEW {} RENAME TO {}", "RENAME", "{}"),
        ("ALTER TYPE status RENAME ATTRIBUTE a TO b", "RENAME MEMBER", "a"),
    ],
)  # fmt: skip
def test_sql_contractions_detect_each_removal(sql: str, kind: str, target: str) -> None:
    found = {(c.kind, c.target) for c in sql_contractions(sql, "upgrade")}

    assert (kind, target) in found


@pytest.mark.parametrize(
    "sql",
    [
        "CREATE OR REPLACE FUNCTION public.f() RETURNS int LANGUAGE sql AS $$ SELECT 1 $$",
        "DROP POLICY lodge_access_refresh_barrier ON entities",
        "DROP TRIGGER IF EXISTS trg ON entities",
        "DROP INDEX IF EXISTS ix_entities_name",
        "ALTER TABLE t DROP CONSTRAINT IF EXISTS ck_t_kind",
        "ALTER TABLE t ALTER COLUMN c DROP NOT NULL, ALTER COLUMN d DROP DEFAULT",
        "ALTER TABLE t RENAME CONSTRAINT a TO b",
        "ALTER INDEX ix_a RENAME TO ix_b",
        "ALTER FUNCTION public.f() SET search_path=pg_catalog,public",
        "DROP TABLE pg_temp.unify_keys",
        "-- DROP TABLE commented_out\nSELECT 1",
        # Runs when the function is called, not during the migration.
        "CREATE FUNCTION public.drop_asset(p text) RETURNS void LANGUAGE plpgsql AS $fn$ "
        "BEGIN EXECUTE format('DROP TABLE public.%I', p); END $fn$",
    ],
)
def test_sql_contractions_ignore_non_contractions(sql: str) -> None:
    assert sql_contractions(sql, "upgrade") == []


# --- The ratchet against synthetic migrations --------------------------------


def _write(path: pathlib.Path, source: str) -> pathlib.Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(textwrap.dedent(source).lstrip(), encoding="utf-8")
    return path


def test_ratchet_flags_a_function_drop_while_the_old_release_still_calls_it(
    tmp_path: pathlib.Path,
) -> None:
    """The 0888 case: refresh_barrier.py in the previous release still
    called lodge_pending_access_projects() when this ran."""
    _write(
        tmp_path / "versions" / "9999_drop_pending_access.py",
        """
        from alembic import op

        def upgrade() -> None:
            op.execute("ALTER TYPE public.lodge_entity_read_inputs DROP ATTRIBUTE pending")
            op.execute("DROP FUNCTION public.lodge_pending_access_projects()")

        def downgrade() -> None:
            pass
        """,
    )

    offenders = _unacknowledged(tmp_path / "versions")
    found = {
        str(c) for c in upgrade_contractions(tmp_path / "versions" / "9999_drop_pending_access.py")
    }

    assert offenders == ["9999_drop_pending_access.py"]
    assert "DROP FUNCTION public.lodge_pending_access_projects (upgrade)" in found


def test_ratchet_reads_sql_files_the_upgrade_loads(tmp_path: pathlib.Path) -> None:
    _write(tmp_path / "sql" / "9999_retire.sql", "ALTER TABLE entities DROP COLUMN legacy_flag;\n")
    migration = _write(
        tmp_path / "versions" / "9999_retire.py",
        """
        from pathlib import Path
        from alembic import op

        _SQL = Path(__file__).parents[2] / "sql"

        def upgrade() -> None:
            op.execute((_SQL / "9999_retire.sql").read_text())

        def downgrade() -> None:
            pass
        """,
    )

    found = {str(c) for c in upgrade_contractions(migration)}

    assert found == {"DROP COLUMN legacy_flag (9999_retire.sql)"}


def test_ratchet_follows_helpers_and_fstring_file_names(tmp_path: pathlib.Path) -> None:
    _write(tmp_path / "sql" / "9999_part_a.sql", "DROP VIEW legacy_view;\n")
    _write(
        tmp_path / "retire_helper.py",
        """
        from pathlib import Path

        def retire(op, part: str) -> None:
            op.execute((Path(__file__).parent / "sql" / f"9999_part_{part}.sql").read_text())
            op.execute(f"ALTER TABLE {part} RENAME TO {part}_old")
        """,
    )
    migration = _write(
        tmp_path / "versions" / "9999_helper.py",
        """
        from alembic import op
        from backend.migrations.retire_helper import retire

        def upgrade() -> None:
            retire(op, "a")

        def downgrade() -> None:
            pass
        """,
    )

    found = {str(c) for c in upgrade_contractions(migration)}

    assert found == {"DROP VIEW legacy_view (9999_part_a.sql)", "RENAME {} (upgrade)"}


def test_ratchet_flags_alembic_helper_contractions(tmp_path: pathlib.Path) -> None:
    migration = _write(
        tmp_path / "versions" / "9999_helpers.py",
        """
        from alembic import op

        def upgrade() -> None:
            op.drop_column("t", "c")
            op.alter_column("t", "a", new_column_name="b")
            op.add_column("t", None)

        def downgrade() -> None:
            op.drop_table("t")
        """,
    )

    kinds = [c.kind for c in upgrade_contractions(migration)]

    assert kinds == ["op.drop_column", "op.alter_column"]


def test_ratchet_ignores_drops_reachable_only_from_downgrade(tmp_path: pathlib.Path) -> None:
    migration = _write(
        tmp_path / "versions" / "9999_expand.py",
        '''
        """Docstrings may say DROP TABLE without dropping anything."""
        from alembic import op

        _DROP = "DROP TABLE new_table"

        def _undo() -> None:
            op.execute(_DROP)
            op.execute("ALTER TABLE t DROP COLUMN added")

        def upgrade() -> None:
            op.execute("CREATE TABLE new_table (id int)")
            op.execute("CREATE OR REPLACE FUNCTION f() RETURNS int AS $$ SELECT 1 $$ LANGUAGE sql")
            op.execute("DROP POLICY p ON new_table")

        def downgrade() -> None:
            _undo()
        ''',
    )

    assert upgrade_contractions(migration) == []
