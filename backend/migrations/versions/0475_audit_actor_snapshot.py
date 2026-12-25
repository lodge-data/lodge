"""Keep audit actor identities immutable after user deletion.

Revision ID: 0475
Revises: 0474
Create Date: 2026-08-25 20:15:00.000000
"""

from __future__ import annotations

from typing import Sequence, Union

from alembic import op

revision: str = "0475"
down_revision: Union[str, None] = "0474"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CONSTRAINT = "audit_log_actor_user_id_fkey"


def upgrade() -> None:
    # actor_user_id is an immutable audit snapshot. ON DELETE SET NULL changed
    # already-hashed history whenever a user was removed.
    op.drop_constraint(_CONSTRAINT, "audit_log", type_="foreignkey")


def downgrade() -> None:
    # NOT VALID permits immutable snapshots of already-deleted users to remain
    # while restoring the prior constraint for new writes on an old release.
    op.execute(
        f"""
        ALTER TABLE audit_log
        ADD CONSTRAINT {_CONSTRAINT}
        FOREIGN KEY (actor_user_id) REFERENCES users(id)
        ON DELETE SET NULL NOT VALID
        """
    )
