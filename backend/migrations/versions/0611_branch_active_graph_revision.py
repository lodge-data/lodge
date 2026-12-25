"""A branch's own active entity graph revision pointer.

Identity resolution inside a branch activated its revision by writing
``projects.active_entity_graph_revision_id``, Main's pointer. Main cannot see a
branch-labelled revision, so from the first branch activation Main's pointer
resolved to nothing and Main lost every dedup and canonical resolution, before
any merge. ``project_branches.active_entity_graph_revision_id`` holds the
branch's head instead; NULL reads Main's.

A nullable column without a default is a catalog-only change, run under a
brief, retried ACCESS EXCLUSIVE lock (``lock_retry``).

Pointers a branch already moved are repaired: a project whose pointer names a
branch-labelled active revision hands it to that branch and points back at
Main's own active revision (at most one per scope), or at nothing when Main has
none. Both statements touch only the project rows whose pointer is wrong.

Revision ID: 0611
Revises: 0610
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0611"
down_revision = "0610"
branch_labels = None
depends_on = None

# Hand a leaked pointer to its branch, then point Main back at its own head.
REPAIR_LEAKED_POINTERS = (
    """
    UPDATE project_branches branch
    SET active_entity_graph_revision_id = revision.id
    FROM projects project
    JOIN entity_graph_revisions revision
      ON revision.id = project.active_entity_graph_revision_id
    WHERE revision.project_branch_id = branch.id
      AND revision.status = 'active'
      AND branch.active_entity_graph_revision_id IS NULL
    """,
    """
    UPDATE projects project
    SET active_entity_graph_revision_id = (
        SELECT main.id FROM entity_graph_revisions main
        WHERE main.project_id = project.id
          AND main.project_branch_id IS NULL
          AND main.status = 'active'
        LIMIT 1
    )
    FROM entity_graph_revisions revision
    WHERE revision.id = project.active_entity_graph_revision_id
      AND revision.project_branch_id IS NOT NULL
    """,
)


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE project_branches "
            "ADD COLUMN IF NOT EXISTS active_entity_graph_revision_id UUID",
        ],
    )
    for statement in REPAIR_LEAKED_POINTERS:
        op.execute(statement)


def downgrade() -> None:
    execute_with_lock_retries(
        op,
        ["ALTER TABLE project_branches DROP COLUMN IF EXISTS active_entity_graph_revision_id"],
    )
