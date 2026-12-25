"""Repair branch ledgers left behind by stale relationship cleanup.

Revision ID: 0477
Revises: 0476a
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "0477"
down_revision = "0476a"
branch_labels = None
depends_on = None

_DELETED_FINGERPRINT = "2f317f6068d049aac1f5960d17a4eb48cf05400de88393943ea2088ea2e15d75"


def upgrade() -> None:
    # Relationship contribution cleanup used to delete a branch-owned edge
    # without changing its ledger row. A later commit therefore kept promising
    # a resource that no longer existed, making every merge fail readiness.
    # Only untouched active branches are repaired: promoted branches have
    # intentionally moved their rows to Main and must not be rewritten as
    # deletions.
    op.execute(
        sa.text(
            """
            UPDATE project_branch_changes AS change
               SET change_type = 'deleted',
                   after_fingerprint = :deleted_fingerprint,
                   staged = false,
                   staged_fingerprint = NULL,
                   staged_at = NULL,
                   staged_by = NULL,
                   updated_at = CURRENT_TIMESTAMP
              FROM project_branches AS branch
             WHERE branch.id = change.branch_id
               AND branch.status = 'active'
               AND branch.merged_at IS NULL
               AND change.resource_kind = 'relationship'
               AND change.change_type <> 'deleted'
               AND NOT EXISTS (
                    SELECT 1
                      FROM entity_relationships AS relationship
                     WHERE relationship.id = change.resource_id
                       AND relationship.project_branch_id = change.branch_id
               )
            """
        ).bindparams(deleted_fingerprint=_DELETED_FINGERPRINT)
    )


def downgrade() -> None:
    # The removed relationship rows cannot be reconstructed. Keeping their
    # explicit tombstones is valid for the previous application version.
    pass
