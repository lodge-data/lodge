"""connector_configs.credentials_saved_by

A source can hold a key someone pasted instead of a reusable login. The
Connections pages show whose sign-in every connection uses, so the person who
saved that key is now recorded. Existing rows take the actor of the latest
audited key rotation; older ones stay NULL and read as "not recorded".
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0782"
down_revision = "0781"
branch_labels = None
depends_on = None


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            "ALTER TABLE connector_configs ADD COLUMN IF NOT EXISTS credentials_saved_by UUID",
            """
            UPDATE connector_configs AS c
            SET credentials_saved_by = latest.actor_user_id
            FROM (
                SELECT DISTINCT ON (target_id) target_id, actor_user_id
                FROM audit_log
                WHERE event_type = 'connector.credentials.rotated'
                  AND actor_user_id IS NOT NULL
                ORDER BY target_id, created_at DESC
            ) AS latest
            WHERE c.credentials_saved_by IS NULL
              AND c.account_id IS NULL
              AND latest.target_id = c.id::text
            """,
        ],
    )


def downgrade() -> None:
    execute_with_lock_retries(
        op, ["ALTER TABLE connector_configs DROP COLUMN IF EXISTS credentials_saved_by"]
    )
