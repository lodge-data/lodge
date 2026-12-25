"""Make pending-invitation email uniqueness per tenant.

Revision ID: 0643
Revises: 0642

``ix_pending_user_invitations_email_unique`` was unique on ``email`` alone, so
one tenant's invitation for an address blocked every other tenant from inviting
the same address. Tenant admins now create invitations for their own tenant, so
the key is ``(tenant, email)``.

``tenant_id`` is NULL for deployment-level invitations. A plain unique index
treats NULLs as distinct and would allow duplicate deployment-level rows, so
uniqueness is two partial indexes: ``(tenant_id, email)`` where the tenant is
set, and ``(email)`` where it is NULL. That is not ``NULLS NOT DISTINCT``
(which collapsed provenance rows once, see 0393), and it avoids an expression
index, which row-level security bars from use and would move the table to the
writes-only policy tier. ``email`` is lowercased at the service layer, the same
invariant the old index relied on.

Upgrade cannot violate the new index: any two rows it would collide are already
colliding under the old, stricter email-only index. Downgrade restores the
stricter index, which per-tenant duplicates would violate, so it counts them
first and fails loudly instead of deleting rows.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0643"
down_revision = "0642"
branch_labels = None
depends_on = None

_TENANT = "ix_pending_user_invitations_tenant_email_unique"
_DEPLOYMENT = "ix_pending_user_invitations_deployment_email_unique"
_OLD = "ix_pending_user_invitations_email_unique"


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            f"CREATE UNIQUE INDEX IF NOT EXISTS {_TENANT} ON pending_user_invitations "
            "(tenant_id, email) WHERE tenant_id IS NOT NULL",
            f"CREATE UNIQUE INDEX IF NOT EXISTS {_DEPLOYMENT} ON pending_user_invitations "
            "(email) WHERE tenant_id IS NULL",
            f"DROP INDEX IF EXISTS {_OLD}",
        ],
    )


def downgrade() -> None:
    duplicates = (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT email, count(*) FROM pending_user_invitations "
                "GROUP BY email HAVING count(*) > 1"
            )
        )
        .all()
    )
    if duplicates:
        raise RuntimeError(
            "Cannot restore the email-only unique index: "
            f"{len(duplicates)} email(s) have invitations in more than one tenant "
            f"(first: {duplicates[0][0]!r}). Resolve them manually; nothing was deleted."
        )
    execute_with_lock_retries(
        op,
        [
            f"CREATE UNIQUE INDEX IF NOT EXISTS {_OLD} ON pending_user_invitations (email)",
            f"DROP INDEX IF EXISTS {_TENANT}",
            f"DROP INDEX IF EXISTS {_DEPLOYMENT}",
        ],
    )
