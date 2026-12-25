"""Personal Gmail sends through the user's Gmail connector login.

The personal "gmail" email provider used to send over SMTP with a Gmail App
Password the user pasted into Lodge. It now sends through the Gmail API with
one of the user's own Gmail connector logins (``connector_accounts``) that has
the ``gmail.send`` action, so the OAuth grant is the only Gmail credential.

* ``user_email_identities.gmail_account_id`` points at that login. Deleting
  the login clears the pointer (the account reads as not ready).
* Stored App Passwords are removed from every encrypted credential bundle,
  not left at rest unused, and rows that sent with one drop back to "no
  provider chosen" with their mailbox cleared: the address was typed by the
  user, while the new path records the one Google reports for the login.
* ``gmail_app_password_updated_at`` is dropped.

``user_email_identities`` holds at most one row per user and nothing writes it
in bulk, so the purge reads and rewrites the affected rows in one pass. The
DDL steps run through ``execute_with_lock_retries`` so no lock is held across
steps or queued for long behind a reader.

Revision ID: 0935_personal_gmail_login
Revises: 0934_outbound_email_queue
"""

import sqlalchemy as sa
from alembic import op

from backend.migrations.lock_retry import execute_with_lock_retries

revision = "0935_personal_gmail_login"
down_revision = "0934_outbound_email_queue"
branch_labels = None
depends_on = None

_APP_PASSWORD_KEY = "gmail.app_password"


def _purge_app_passwords(bind: sa.Connection) -> None:
    from cryptography.fernet import InvalidToken

    from backend.core.connectors.security.crypto import (
        decrypt_credentials,
        encrypt_credentials,
    )

    rows = bind.execute(
        sa.text(
            "SELECT id, credentials_encrypted FROM user_email_identities "
            "WHERE credentials_encrypted IS NOT NULL OR provider = 'gmail'"
        )
    ).all()
    for row_id, encrypted in rows:
        try:
            bundle = decrypt_credentials(encrypted) if encrypted else {}
        except (InvalidToken, ValueError, TypeError):
            # Sealed under a retired key: nothing can read it, the app already
            # treats it as empty, and failing here would block the deploy.
            bundle = {}
        if _APP_PASSWORD_KEY in bundle:
            bundle.pop(_APP_PASSWORD_KEY)
            encrypted = encrypt_credentials(bundle) if bundle else None
        bind.execute(
            sa.text(
                "UPDATE user_email_identities SET credentials_encrypted = :encrypted, "
                "provider = CASE WHEN provider = 'gmail' THEN NULL ELSE provider END, "
                "gmail_address = CASE WHEN provider = 'gmail' THEN NULL ELSE gmail_address END "
                "WHERE id = :row_id"
            ),
            {"encrypted": encrypted, "row_id": row_id},
        )


def upgrade() -> None:
    with op.get_context().autocommit_block():
        execute_with_lock_retries(
            op,
            [
                "ALTER TABLE user_email_identities ADD COLUMN IF NOT EXISTS gmail_account_id uuid",
                "ALTER TABLE user_email_identities "
                "DROP CONSTRAINT IF EXISTS fk_user_email_identities_gmail_account; "
                "ALTER TABLE user_email_identities "
                "ADD CONSTRAINT fk_user_email_identities_gmail_account "
                "FOREIGN KEY (gmail_account_id) REFERENCES connector_accounts (id) "
                "ON DELETE SET NULL",
            ],
        )
        op.execute(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS "
            "ix_user_email_identities_gmail_account_id "
            "ON user_email_identities (gmail_account_id)"
        )
    _purge_app_passwords(op.get_bind())
    with op.get_context().autocommit_block():
        execute_with_lock_retries(
            op,
            [
                "ALTER TABLE user_email_identities "
                "DROP COLUMN IF EXISTS gmail_app_password_updated_at",
            ],
        )


def downgrade() -> None:
    # The purged App Passwords are not restorable: a downgraded personal Gmail
    # account has to be set up again.
    with op.get_context().autocommit_block():
        execute_with_lock_retries(
            op,
            [
                "ALTER TABLE user_email_identities "
                "ADD COLUMN IF NOT EXISTS gmail_app_password_updated_at timestamptz",
            ],
        )
        op.execute("DROP INDEX CONCURRENTLY IF EXISTS ix_user_email_identities_gmail_account_id")
        execute_with_lock_retries(
            op,
            [
                "ALTER TABLE user_email_identities "
                "DROP CONSTRAINT IF EXISTS fk_user_email_identities_gmail_account",
                "ALTER TABLE user_email_identities DROP COLUMN IF EXISTS gmail_account_id",
            ],
        )
