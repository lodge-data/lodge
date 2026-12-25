"""Let a person move their login email to a new address they prove they own.

``email_change_requests`` holds each request: the new address, the hash of the
single-use link token sent to it, when it expires, and how it ended. A partial
unique index keeps one pending request per account.

A person's administrative export (``lodge_admin_export``) reads only the
sections its private manifest names, so the two sections the application
export has for this table are added at the end of the user manifest: the
person's own requests and the ones they started for others as an
administrator. Neither carries the token hash. A fresh database already gets
them from ``0738_admin_export_manifest.json``, so each insert skips a label
that is already there.

Revision ID: 0955_email_change_requests
Revises: 0954_organization_purge_request
"""

from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0955_email_change_requests"
down_revision = "0954_organization_purge_request"
branch_labels = None
depends_on = None

_EXPORT_COLUMNS = (
    "ARRAY['created_at', 'updated_at', 'id', 'user_id', 'new_email', 'status', "
    "'expires_at', 'requested_by_user_id', 'finished_at']"
)
# (position, label, filter column) in the user export manifest.
_EXPORT_SECTIONS = (
    (36, "email_change_requests", "user_id"),
    (37, "email_changes_i_started", "requested_by_user_id"),
)


def upgrade() -> None:
    execute_with_lock_retries(
        op,
        [
            """
            CREATE TABLE IF NOT EXISTS email_change_requests (
                id uuid PRIMARY KEY DEFAULT gen_random_uuid(),
                created_at timestamptz NOT NULL DEFAULT now(),
                updated_at timestamptz NOT NULL DEFAULT now(),
                user_id uuid NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                new_email varchar(320) NOT NULL,
                token_hash varchar(64) NOT NULL,
                status varchar(16) NOT NULL DEFAULT 'pending',
                expires_at timestamptz NOT NULL,
                requested_by_user_id uuid REFERENCES users(id) ON DELETE SET NULL,
                finished_at timestamptz
            )
            """,
            "CREATE UNIQUE INDEX IF NOT EXISTS ix_email_change_requests_token_hash "
            "ON email_change_requests (token_hash)",
            "CREATE INDEX IF NOT EXISTS ix_email_change_requests_user_id "
            "ON email_change_requests (user_id)",
            "CREATE INDEX IF NOT EXISTS ix_email_change_requests_requested_by_user_id "
            "ON email_change_requests (requested_by_user_id)",
            "CREATE UNIQUE INDEX IF NOT EXISTS uq_email_change_requests_pending_user "
            "ON email_change_requests (user_id) WHERE status = 'pending'",
        ],
    )
    for position, label, column in _EXPORT_SECTIONS:
        op.execute(
            "INSERT INTO lodge_private.admin_export_manifest "
            "(mode, position, label, table_name, filter_column, columns, aliases, "
            "has_tenant, query_kind) "
            f"VALUES ('user', {position}, '{label}', 'email_change_requests', '{column}', "
            f"{_EXPORT_COLUMNS}, '{{}}'::jsonb, false, 'direct') "
            "ON CONFLICT (mode, label) DO NOTHING"
        )


def downgrade() -> None:
    labels = ", ".join(f"'{label}'" for _, label, _ in _EXPORT_SECTIONS)
    op.execute(
        "DELETE FROM lodge_private.admin_export_manifest "
        f"WHERE mode = 'user' AND label IN ({labels})"
    )
    execute_with_lock_retries(op, ["DROP TABLE IF EXISTS email_change_requests"])
