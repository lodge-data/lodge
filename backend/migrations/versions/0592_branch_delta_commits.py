"""Delta branch commits: a commit stores only the entries it changes.

Every commit so far froze the branch's full cumulative tree, however few
entries it changed. Commits now carry a per-branch ``seq`` and a
``format``: existing commits are format 1 snapshots and stay readable as they
are; new commits are format 2 and write one entry per staged change, marking
the entry they replace with ``superseded_seq``. ``seq`` is backfilled in the
order the code has always chosen a commit's parent (newest ``created_at``), so
it matches each branch's existing chain.

All added columns are nullable or carry a constant default, so the large entry
table is not rewritten. Its delta index is built online by 0593.

Revision ID: 0592
Revises: 0591
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0592"
down_revision = "0591"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("project_branch_commits", sa.Column("seq", sa.Integer(), nullable=True))
    op.add_column(
        "project_branch_commits",
        sa.Column("format", sa.SmallInteger(), nullable=False, server_default="1"),
    )
    op.add_column("project_branch_commits", sa.Column("entry_count", sa.BigInteger()))
    op.add_column("project_branch_commits", sa.Column("base_commit_id", UUID(as_uuid=True)))
    op.execute(
        """
        UPDATE project_branch_commits AS target SET seq = ordered.seq
          FROM (
            SELECT id, row_number() OVER (
                       PARTITION BY branch_id ORDER BY created_at, id
                   ) AS seq
              FROM project_branch_commits
          ) AS ordered
         WHERE target.id = ordered.id
        """
    )
    op.alter_column("project_branch_commits", "seq", nullable=False)
    op.create_unique_constraint(
        "uq_project_branch_commits_seq", "project_branch_commits", ["branch_id", "seq"]
    )
    op.create_check_constraint(
        "ck_project_branch_commits_format", "project_branch_commits", "format IN (1, 2)"
    )
    op.add_column("project_branch_commit_entries", sa.Column("commit_seq", sa.Integer()))
    op.add_column("project_branch_commit_entries", sa.Column("superseded_seq", sa.Integer()))


def downgrade() -> None:
    # Without commit_seq/superseded_seq a delta commit reads as a snapshot of
    # only its own changes; refuse rather than silently shrink committed trees.
    if (
        op.get_bind()
        .execute(sa.text("SELECT 1 FROM project_branch_commits WHERE format = 2 LIMIT 1"))
        .first()
    ):
        raise RuntimeError("delta branch commits exist; they cannot be downgraded to snapshots")
    op.drop_column("project_branch_commit_entries", "superseded_seq")
    op.drop_column("project_branch_commit_entries", "commit_seq")
    op.drop_constraint("ck_project_branch_commits_format", "project_branch_commits")
    op.drop_constraint("uq_project_branch_commits_seq", "project_branch_commits")
    for column in ("base_commit_id", "entry_count", "format", "seq"):
        op.drop_column("project_branch_commits", column)
