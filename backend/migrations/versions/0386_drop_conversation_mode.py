"""Drop the conversation research/build mode column.

Research mode is gone: every conversation now loads the full tool
registry, so a per-conversation trust flag has nothing left to select.
The column is dropped rather than left in place because a stale
``mode`` value that no longer gates anything is worse than no column --
it reads like a control that still works.

Downgrade restores the column with its original ``build`` default. It
cannot restore the per-conversation values, which is honest: the
distinction those values encoded no longer exists in the code.
"""

import sqlalchemy as sa
from alembic import op

revision = "0386"
down_revision = "0385"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("conversations", "mode")


def downgrade() -> None:
    op.add_column(
        "conversations",
        sa.Column(
            "mode",
            sa.Text(),
            nullable=False,
            server_default="build",
        ),
    )
