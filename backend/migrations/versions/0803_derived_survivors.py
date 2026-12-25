"""Derived survivor values and reasoned entity archives.

``entities.fold_provenance`` records what activation folded onto a survivor
from each member, so splitting a member off removes exactly that.
``entities.archived_reason`` records why a row is archived, so a split
restores only the members the merge being undone archived.

Revision ID: 0803
Revises: 0802
"""

from __future__ import annotations

from pathlib import Path

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0803"
down_revision = "0802"
branch_labels = None
depends_on = None

_SQL = Path(__file__).parents[1] / "sql"
_TRIGGER = "lodge_entity_archive_reason"

# Members the active revisions already hold archived were archived by their
# merge. Rows archived any other way stay reasonless and are never restored by
# a split, the same rule a new archive follows. A branch revision archives
# only the branch's own rows, so the row must belong to the revision's scope.
_BACKFILL_MERGE_ARCHIVES = """
UPDATE entities AS entity_row
SET archived_reason = 'merge'
FROM (
    SELECT DISTINCT merged.member_entity_id, active.branch_id
    FROM (
        SELECT p.active_entity_graph_revision_id AS revision_id, NULL::uuid AS branch_id
        FROM projects p
        WHERE p.active_entity_graph_revision_id IS NOT NULL
        UNION ALL
        SELECT b.active_entity_graph_revision_id, b.id
        FROM project_branches b
        WHERE b.active_entity_graph_revision_id IS NOT NULL
    ) active
    JOIN entity_graph_effective_memberships merged ON merged.revision_id = active.revision_id
    WHERE merged.canonical_entity_id <> merged.member_entity_id
) merged_member
WHERE entity_row.id = merged_member.member_entity_id
  AND entity_row.project_branch_id IS NOT DISTINCT FROM merged_member.branch_id
  AND entity_row.archived_at IS NOT NULL
  AND entity_row.archived_reason IS NULL
"""


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE entities ADD COLUMN IF NOT EXISTS archived_reason text",
            "ALTER TABLE entities ADD COLUMN IF NOT EXISTS fold_provenance jsonb",
        ],
    )
    op.execute((_SQL / "0803_derived_survivors.sql").read_text())
    execute_with_lock_retries(
        op,
        [
            f"CREATE OR REPLACE TRIGGER {_TRIGGER} BEFORE UPDATE OF archived_at ON entities "
            "FOR EACH ROW EXECUTE FUNCTION public.lodge_entity_archive_reason()"
        ],
    )
    op.execute(_BACKFILL_MERGE_ARCHIVES)


def _function(source: str, signature: str) -> str:
    """The ``CREATE FUNCTION`` for ``signature`` in a migration SQL file, replaceable in place."""

    text = (_SQL / source).read_text()
    start = text.index(f"CREATE FUNCTION {signature}")
    end = text.index("$fn$;\n", start) + len("$fn$;\n")
    return text[start:end].replace("CREATE FUNCTION", "CREATE OR REPLACE FUNCTION", 1)


def downgrade() -> None:
    execute_with_lock_retries(
        op,
        [f"DROP TRIGGER IF EXISTS {_TRIGGER} ON entities"],
    )
    op.execute("DROP FUNCTION IF EXISTS public.lodge_entity_archive_reason()")
    op.execute("DROP FUNCTION IF EXISTS public.lodge_unfold_entity_profile_edits(uuid,uuid,uuid[])")
    op.execute(
        _function(
            "0799_fold_released_member_values.sql",
            "lodge_private.fold_released_member_values(",
        )
    )
    op.execute(
        _function(
            "0798_fold_entity_profile_edits.sql",
            "public.lodge_fold_entity_profile_edits(",
        )
    )
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE entities DROP COLUMN IF EXISTS fold_provenance",
            "ALTER TABLE entities DROP COLUMN IF EXISTS archived_reason",
        ],
    )
