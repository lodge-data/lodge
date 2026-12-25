"""Drop conversation rows from the branch change ledger and commit trees.

Revision ID: 0560
Revises: 0559

Conversations are conversation-plane state: person-owned, visible from every
branch, exempt from copy-on-write, and never promoted. The branch write guard
still recorded one ledger row per conversation written inside a branch, and a
commit froze that row into its tree. No check could then be satisfied: the
kind has no forkable model, so ``committed_resources_present`` reported every
committed conversation as missing, and every new message changed the
conversation's fingerprint after the commit. The guard no longer records them;
this removes the rows it already wrote so existing branches can merge. A
commit's ``tree_fingerprint`` was hashed over its entries at commit time and is
not recomputed here: it is informational and nothing verifies it, so a commit
that lost conversation entries keeps the hash it was written with.
"""

from alembic import op

revision = "0560"
down_revision = "0559"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("DELETE FROM project_branch_commit_entries WHERE resource_kind = 'conversation'")
    op.execute("DELETE FROM project_branch_changes WHERE resource_kind = 'conversation'")


def downgrade() -> None:
    # The removed rows were never valid branch content, and the guard that
    # produced them is gone, so there is nothing to restore.
    pass
